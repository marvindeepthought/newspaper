// TDD section 5: the events store is append-only. Flags any put, delete or clear on
// the events store, and update or delete on a cursor opened over it, in app/src/.
// Static and name-based: a call counts as "on the events store" when its receiver
// chain names the store ("events" or STORES.events) in a transaction or objectStore
// call, or is a variable assigned from such a chain.

const STORE_WRITES = new Set(["put", "delete", "clear"]);
const CURSOR_WRITES = new Set(["update", "delete"]);
const SCOPE_CALLS = new Set(["transaction", "objectStore"]);

function propName(member) {
  if (member.type !== "MemberExpression") return null;
  if (!member.computed && member.property.type === "Identifier") return member.property.name;
  if (member.property.type === "Literal" && typeof member.property.value === "string") return member.property.value;
  return null;
}

/** "events" or STORES.events (or an array holding one), as a store name argument. */
function namesEvents(node) {
  if (!node) return false;
  if (node.type === "Literal") return node.value === "events";
  if (node.type === "TemplateLiteral") return node.expressions.length === 0 && node.quasis[0].value.cooked === "events";
  if (node.type === "MemberExpression") return propName(node) === "events";
  if (node.type === "ArrayExpression") return node.elements.some(namesEvents);
  if (node.type === "TSAsExpression" || node.type === "TSNonNullExpression") return namesEvents(node.expression);
  return false;
}

function unwrap(node) {
  while (
    node &&
    (node.type === "AwaitExpression" ||
      node.type === "TSAsExpression" ||
      node.type === "TSNonNullExpression" ||
      node.type === "ChainExpression")
  ) {
    node = node.type === "AwaitExpression" ? node.argument : node.expression;
  }
  return node;
}

/** True when the receiver chain of `node` reaches the events store. */
function touchesEvents(node, tainted) {
  node = unwrap(node);
  while (node) {
    if (node.type === "Identifier") return tainted.has(node.name);
    if (node.type === "CallExpression") {
      const name = propName(node.callee);
      if (name && SCOPE_CALLS.has(name) && namesEvents(node.arguments[0])) return true;
      node = unwrap(node.callee.type === "MemberExpression" ? node.callee.object : null);
    } else if (node.type === "MemberExpression") {
      node = unwrap(node.object);
    } else {
      return false;
    }
  }
  return false;
}

export default {
  meta: {
    type: "problem",
    docs: { description: "The events store is append-only: no put, delete, clear or cursor update/delete." },
    messages: { write: "The events store is append-only (TDD section 5): `{{method}}` is not allowed; use add." },
    schema: [],
  },
  create(context) {
    const tainted = new Set();
    const declarators = [];
    const calls = [];
    return {
      VariableDeclarator(node) {
        if (node.id.type === "Identifier" && node.init) declarators.push(node);
      },
      AssignmentExpression(node) {
        if (node.left.type === "Identifier") declarators.push({ id: node.left, init: node.right });
      },
      CallExpression(node) {
        calls.push(node);
      },
      "Program:exit"() {
        // Spread taint through assignments until nothing changes (cursor = await tx.store.openCursor(), etc.).
        let changed = true;
        while (changed) {
          changed = false;
          for (const d of declarators) {
            if (!tainted.has(d.id.name) && touchesEvents(d.init, tainted)) {
              tainted.add(d.id.name);
              changed = true;
            }
          }
        }
        for (const node of calls) {
          const method = propName(node.callee);
          if (!method) continue;
          const receiver = node.callee.object;
          // db.put("events", ...), db.delete(STORES.events, ...), db.clear("events")
          const direct = STORE_WRITES.has(method) && namesEvents(node.arguments[0]);
          const onStore =
            (STORE_WRITES.has(method) || CURSOR_WRITES.has(method)) && touchesEvents(receiver, tainted);
          if (direct || onStore) context.report({ node, messageId: "write", data: { method } });
        }
      },
    };
  },
};
