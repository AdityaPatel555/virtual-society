import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { postComment } from "../src/lib/api.ts";
import {
  buildCommentTree,
  countSubtreeDescendants,
  type CommentThreadNode,
} from "../src/lib/discussionState.ts";
import type { DiscussionMessage } from "../src/lib/types.ts";

function makeMessage(
  overrides: Partial<DiscussionMessage> & Pick<DiscussionMessage, "id" | "sequence_number">,
): DiscussionMessage {
  return {
    discussion_id: "disc-1",
    author_handle: "maya_builds",
    author_type: "inhabitant",
    content: "Test comment",
    phase: "initial",
    created_at: "2026-11-29T10:00:00Z",
    ...overrides,
  };
}

describe("buildCommentTree & subtree helpers", () => {
  it("nests replies, excludes question phase, and promotes question/orphan replies to top level", () => {
    const question = makeMessage({
      id: "q-0",
      sequence_number: 0,
      author_handle: "you",
      author_type: "human",
      phase: "question",
      content: "Should teams standardize prompts?",
    });
    const rootFromNull = makeMessage({
      id: "m-1",
      sequence_number: 1,
      reply_to_message_id: null,
    });
    const rootFromQuestion = makeMessage({
      id: "m-2",
      sequence_number: 2,
      author_handle: "hlindqvist_cs",
      reply_to_message_id: "q-0",
    });
    const orphanRoot = makeMessage({
      id: "m-3",
      sequence_number: 3,
      author_handle: "devon_sophomore",
      reply_to_message_id: "missing-parent-99",
    });
    const childA = makeMessage({
      id: "m-4",
      sequence_number: 4,
      author_handle: "you",
      author_type: "human",
      phase: "human",
      reply_to_message_id: "m-1",
    });
    const grandchild = makeMessage({
      id: "m-5",
      sequence_number: 5,
      author_handle: "maya_builds",
      phase: "social",
      reply_to_message_id: "m-4",
    });
    const childB = makeMessage({
      id: "m-6",
      sequence_number: 6,
      author_handle: "kenji_oss",
      phase: "social",
      reply_to_message_id: "m-1",
    });

    const tree = buildCommentTree([
      childB,
      grandchild,
      orphanRoot,
      rootFromQuestion,
      question,
      childA,
      rootFromNull,
    ]);

    assert.deepEqual(
      tree.map((node) => node.message.id),
      ["m-1", "m-2", "m-3"],
    );
    assert.equal(tree[0]?.depth, 0);
    assert.equal(tree[0]?.descendantCount, 3);
    assert.equal(countSubtreeDescendants(tree[0]!), 3);

    assert.deepEqual(
      tree[0]?.children.map((node) => node.message.id),
      ["m-4", "m-6"],
    );
    assert.equal(tree[0]?.children[0]?.depth, 1);
    assert.equal(tree[0]?.children[0]?.descendantCount, 1);
    assert.equal(tree[0]?.children[0]?.children[0]?.message.id, "m-5");
    assert.equal(tree[0]?.children[0]?.children[0]?.depth, 2);
    assert.equal(tree[0]?.children[0]?.children[0]?.descendantCount, 0);

    assert.equal(tree[1]?.descendantCount, 0);
    assert.equal(tree[2]?.descendantCount, 0);
  });

  it("preserves deterministic chronological sibling ordering via sequence_number, created_at, and id", () => {
    const parent = makeMessage({
      id: "p-1",
      sequence_number: 1,
      created_at: "2026-11-29T10:00:00Z",
    });
    const replyB = makeMessage({
      id: "r-b",
      sequence_number: 2,
      created_at: "2026-11-29T10:01:00Z",
      reply_to_message_id: "p-1",
    });
    const replyA = makeMessage({
      id: "r-a",
      sequence_number: 2,
      created_at: "2026-11-29T10:01:00Z",
      reply_to_message_id: "p-1",
    });
    const replyEarlier = makeMessage({
      id: "r-z",
      sequence_number: 2,
      created_at: "2026-11-29T10:00:30Z",
      reply_to_message_id: "p-1",
    });
    const replyHigherSeq = makeMessage({
      id: "r-0",
      sequence_number: 3,
      created_at: "2026-11-29T09:59:00Z",
      reply_to_message_id: "p-1",
    });

    const tree = buildCommentTree([replyHigherSeq, replyB, replyA, replyEarlier, parent]);
    assert.equal(tree.length, 1);
    assert.deepEqual(
      tree[0]?.children.map((node) => node.message.id),
      ["r-z", "r-a", "r-b", "r-0"],
    );
  });

  it("guards against self-cycles and mutual cycles without dropping messages", () => {
    const selfCycle = makeMessage({
      id: "self-1",
      sequence_number: 1,
      reply_to_message_id: "self-1",
    });
    const cycleA = makeMessage({
      id: "cyc-a",
      sequence_number: 2,
      reply_to_message_id: "cyc-b",
    });
    const cycleB = makeMessage({
      id: "cyc-b",
      sequence_number: 3,
      reply_to_message_id: "cyc-a",
    });
    const normal = makeMessage({
      id: "norm-4",
      sequence_number: 4,
      reply_to_message_id: null,
    });

    const tree = buildCommentTree([normal, cycleB, cycleA, selfCycle]);

    assert.deepEqual(
      tree.map((node) => node.message.id),
      ["self-1", "cyc-a", "norm-4"],
    );
    assert.deepEqual(
      tree[1]?.children.map((node) => node.message.id),
      ["cyc-b"],
    );
    assert.deepEqual(tree[1]?.children[0]?.children, []);
    assert.equal(tree[1]?.descendantCount, 1);

    // Also verify countSubtreeDescendants handles manually constructed cycles.
    const syntheticA: CommentThreadNode = {
      message: cycleA,
      depth: 0,
      children: [],
      descendantCount: 0,
    };
    const syntheticB: CommentThreadNode = {
      message: cycleB,
      depth: 1,
      children: [syntheticA],
      descendantCount: 0,
    };
    syntheticA.children.push(syntheticB);
    assert.equal(countSubtreeDescendants(syntheticA), 1);
  });
});

describe("postComment reply_to_message_id payload handling", () => {
  it("omits reply_to_message_id when unset/null and includes it when non-null", async () => {
    const originalFetch = globalThis.fetch;
    const bodies: Array<string | undefined> = [];

    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(typeof init?.body === "string" ? init.body : undefined);
      return new Response(
        JSON.stringify(
          makeMessage({
            id: "m-new",
            sequence_number: 10,
            author_handle: "you",
            author_type: "human",
            phase: "human",
            content: "Reply text",
          }),
        ),
        { status: 201 },
      );
    }) as typeof fetch;

    try {
      await postComment("disc-1", "Top level");
      await postComment("disc-1", "Explicit null", null);
      await postComment("disc-1", "Blank reply id", "   ");
      await postComment("disc-1", "Targeted reply", "msg-42");

      assert.equal(bodies[0], JSON.stringify({ content: "Top level" }));
      assert.equal(bodies[1], JSON.stringify({ content: "Explicit null" }));
      assert.equal(bodies[2], JSON.stringify({ content: "Blank reply id" }));
      assert.equal(
        bodies[3],
        JSON.stringify({ content: "Targeted reply", reply_to_message_id: "msg-42" }),
      );
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
