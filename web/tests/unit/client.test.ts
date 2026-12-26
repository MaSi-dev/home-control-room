import { describe, expect, it, vi } from "vitest";
import { ApiError, type Client, createClient } from "../../src/api/client.ts";
import type { Session } from "../../src/api/types.ts";

const session = (id = 1, token = "invented-a"): Session => ({
  user: { id, username: "alex", display_name: "Alex", role: "admin", must_change_password: false },
  csrf_token: token,
});

const json = (body: unknown, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers });
const refusal = (status: number, code: string, more = {}, headers = {}) =>
  json({ error: { code, message: "invented", ...more } }, status, headers);

/** A client that gets these answers, one after the other. */
function setUp(...answers: (Response | Error | (() => Promise<Response>))[]) {
  const calls: { method: string; path: string; token: string | null; body: unknown }[] = [];
  /** Whether the request belongs to the work that has the lock. */
  const withLock: boolean[] = [];
  const limit = new AbortController();
  const onSession = vi.fn();
  const onChange = vi.fn();
  let breaks = 0;
  let waits: Promise<unknown> = Promise.resolve();
  let holds = 0;
  const client = createClient({
    alone(work) {
      const mine = waits.then(async () => {
        holds += 1;
        const result = await work(limit.signal).finally(() => {
          holds -= 1;
        });
        return result;
      });
      waits = mine.catch(() => {});
      return mine;
    },
    onSession,
    onChange,
    period: () => breaks,
    async fetch(input, init) {
      calls.push({
        method: init?.method ?? "GET",
        path: String(input),
        token: new Headers(init?.headers).get("X-CSRF-Token"),
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });
      withLock.push(holds > 0 && init?.signal === limit.signal);
      const answer = answers.shift();
      if (!answer) throw new Error("There was one request too many.");
      if (answer instanceof Error) throw answer;
      return typeof answer === "function" ? answer() : answer;
    },
  });
  const startBreak = () => {
    breaks += 1;
  };
  /** Another tab changes the session until `give` or `refuse` is called. */
  const wait = () => {
    let [give, refuse] = [() => {}, () => {}];
    waits = new Promise<void>((resolve, reject) => {
      give = resolve;
      refuse = () => reject(new DOMException("invented", "AbortError"));
    });
    return { give: () => give(), refuse: () => refuse() };
  };
  const hasLock = () => holds > 0;
  return { client, calls, withLock, hasLock, onSession, onChange, startBreak, wait };
}

const failure = async (promise: Promise<unknown>): Promise<ApiError> => {
  const error = await promise.then(
    () => null,
    (reason) => reason,
  );
  expect(error).toBeInstanceOf(ApiError);
  return error;
};

/** An answer that arrives when the test says so. */
function late() {
  let give = (_: Response) => {};
  const answer = new Promise<Response>((resolve) => {
    give = resolve;
  });
  return { give: (response: Response) => give(response), ask: () => answer };
}

describe("the CSRF token", () => {
  it("goes with every change, but not with reading or the login", async () => {
    const { client, calls } = setUp(
      json(session()),
      json({ items: [] }),
      json({}),
      json({}),
      new Response(null, { status: 204 }),
      json(session()),
      new Response(null, { status: 204 }),
    );
    await client.login({ username: "alex", password: "invented" });
    await client.users();
    await client.createUser({
      username: "jo",
      display_name: "Jo",
      role: "resident",
      password: "invented",
    });
    await client.changeUser(2, { active: false });
    await client.resetPassword(2, { password: "invented" });
    await client.logout();
    expect(calls.map(({ method, token }) => [method, token])).toEqual([
      ["POST", null],
      ["GET", null],
      ["POST", "invented-a"],
      ["PATCH", "invented-a"],
      ["PUT", "invented-a"],
      ["GET", null], // who is here, before the logout
      ["DELETE", "invented-a"],
    ]);
  });

  it("is fetched again if it is old, and the request is sent once more", async () => {
    const { client, calls, onSession } = setUp(
      json(session()),
      refusal(403, "csrf"),
      json(session(1, "invented-b")),
      json({ id: 2 }),
    );
    await client.loadSession();
    await client.changeUser(2, { active: false });
    expect(calls.at(-1)).toMatchObject({ method: "PATCH", token: "invented-b" });
    expect(onSession).toHaveBeenLastCalledWith(session(1, "invented-b"), false);
  });

  it("is only tried once more", async () => {
    const { client } = setUp(
      json(session()),
      refusal(403, "csrf"),
      json(session(1, "invented-b")),
      refusal(403, "csrf"),
    );
    await client.loadSession();
    expect((await failure(client.changeUser(2, {}))).code).toBe("csrf");
  });

  it("never sends a change in the name of another person", async () => {
    const { client, calls } = setUp(
      json(session(1)),
      refusal(403, "csrf"),
      json(session(2, "invented-b")),
    );
    await client.loadSession();
    expect((await failure(client.changeUser(3, { active: false }))).code).toBe("csrf");
    expect(calls).toHaveLength(3);
  });
});

describe("a lost session", () => {
  it("is reported as expired", async () => {
    const { client, onSession } = setUp(json(session()), refusal(401, "not_logged_in"));
    await client.loadSession();
    expect((await failure(client.rooms())).code).toBe("not_logged_in");
    expect(onSession).toHaveBeenLastCalledWith(null, true);
  });

  it("is not expired if there was none", async () => {
    const { client, onSession } = setUp(refusal(401, "not_logged_in"));
    await expect(client.loadSession()).resolves.toBeNull();
    expect(onSession).toHaveBeenCalledWith(null, false);
  });

  it("does not end a newer session with a late answer", async () => {
    let answerLate = (_: Response) => {};
    const late = new Promise<Response>((resolve) => {
      answerLate = resolve;
    });
    const { client, onSession } = setUp(
      json(session()),
      () => late,
      json(session(1, "invented-b")),
    );
    await client.loadSession();
    const old = failure(client.rooms());
    await client.login({ username: "alex", password: "invented" });
    answerLate(refusal(401, "not_logged_in"));
    await old;
    expect(onSession).toHaveBeenLastCalledWith(session(1, "invented-b"), false);
  });

  it("is not lost if a newer question who we are is still on its way", async () => {
    const [old, question] = [late(), late()];
    const { client, onSession } = setUp(json(session(1)), old.ask, question.ask);
    await client.loadSession();
    const rooms = failure(client.rooms());
    const answer = client.loadSession(); // after another person has logged in
    old.give(refusal(401, "not_logged_in"));
    await rooms;
    question.give(json(session(2)));
    expect((await answer)?.user.id).toBe(2);
    expect(onSession.mock.calls).toEqual([
      [session(1), false],
      [session(2), false],
    ]);
  });

  it("does not come back with a late answer from before the logout", async () => {
    let answerLate = (_: Response) => {};
    const late = new Promise<Response>((resolve) => {
      answerLate = resolve;
    });
    const { client, onSession } = setUp(
      json(session()),
      () => late,
      json(session()),
      new Response(null, { status: 204 }),
    );
    await client.loadSession();
    const old = client.loadSession();
    await client.logout();
    answerLate(json(session()));
    expect(await old).toBeNull();
    expect(onSession).toHaveBeenLastCalledWith(null, false);
  });

  it("believes the newest answer, in whatever order they arrive", async () => {
    let answerLate = (_: Response) => {};
    const late = new Promise<Response>((resolve) => {
      answerLate = resolve;
    });
    const { client, onSession } = setUp(json(session(1)), () => late, json(session(2)));
    await client.loadSession();
    const old = client.loadSession();
    await client.loadSession();
    answerLate(json(session(1)));
    expect((await old)?.user.id).toBe(2);
    expect(onSession).toHaveBeenLastCalledWith(session(2), false);
  });

  it("is not the same as a wrong password in the account", async () => {
    const { client, onSession } = setUp(
      json(session()),
      json(session()),
      refusal(401, "wrong_login"),
    );
    await client.loadSession();
    const error = await failure(
      client.changePassword({ current_password: "wrong", new_password: "invented" }),
    );
    expect(error.code).toBe("wrong_login");
    expect(onSession.mock.calls).toEqual([
      [session(), false],
      [session(), false],
    ]);
  });

  it("is fine for the logout", async () => {
    const { client, onSession } = setUp(
      json(session()),
      refusal(401, "not_logged_in"),
      refusal(401, "not_logged_in"),
    );
    await client.loadSession();
    await client.logout();
    expect(onSession).toHaveBeenLastCalledWith(null, false);
  });
});

describe("a break", () => {
  const body = { username: "alex", password: "invented" };
  const words = { current_password: "invented", new_password: "invented-new" };
  const none = () => new Response(null, { status: 204 });

  it.each<[string, (client: Client) => Promise<unknown>, () => Response]>([
    ["login", (client) => client.login(body), () => json(session(1, "invented-old"))],
    ["password", (client) => client.changePassword(words), () => json(session(1, "invented-old"))],
    ["logout", (client) => client.logout(), none],
    ["logout", (client) => client.logout(), () => refusal(401, "not_logged_in")],
  ])("makes an old answer to a %s worthless", async (change, start, answer) => {
    const old = late();
    const { client, calls, hasLock, onSession, onChange, startBreak } = setUp(
      json(session(1)),
      ...(change === "login" ? [] : [json(session(1))]),
      old.ask,
      json(session(2, "invented-b")),
      json(session(2, "invented-b")),
    );
    await client.loadSession();
    const promise = failure(start(client));
    await vi.waitFor(() => expect(calls.at(-1)?.method).not.toBe("GET"));
    startBreak();
    await client.loadSession();
    expect(onSession).toHaveBeenLastCalledWith(session(2, "invented-b"), false);
    onSession.mockClear();
    expect(hasLock(), "the old answer can still bring a cookie").toBe(true);
    old.give(answer());
    expect((await promise).code).toBe("interrupted");
    // It asks once more, because the check after the break could have been too early.
    expect(onSession.mock.calls).toEqual([[session(2, "invented-b"), false]]);
    expect(onChange.mock.calls).toEqual([[change]]);
  });

  it("makes old answers about the session worthless, whatever they say", async () => {
    for (const answer of [json(session(1, "x")), refusal(401, "not_logged_in"), new TypeError()]) {
      const old = late();
      const { client, onSession, startBreak } = setUp(json(session(1)), old.ask);
      await client.loadSession();
      onSession.mockClear();
      const promise = failure(client.loadSession());
      startBreak();
      old.give(answer as Response);
      expect((await promise).code).toBe("interrupted");
      expect(onSession).not.toHaveBeenCalled();
    }
  });

  it("does not end the session with an old answer to any other request", async () => {
    const old = late();
    const { client, onSession, startBreak } = setUp(json(session(1)), old.ask);
    await client.loadSession();
    onSession.mockClear();
    const promise = failure(client.changeUser(2, {}));
    startBreak();
    old.give(refusal(401, "not_logged_in"));
    expect((await promise).code).toBe("interrupted");
    expect(onSession).not.toHaveBeenCalled();
  });

  it("repeats reading, but never a change", async () => {
    const [first, second, change] = [late(), late(), late()];
    const { client, calls, startBreak } = setUp(
      first.ask,
      second.ask,
      json({ items: ["new"] }),
      change.ask,
    );
    const rooms = client.rooms();
    startBreak();
    first.give(json({ items: ["old"] }));
    await vi.waitFor(() => expect(calls).toHaveLength(2));
    startBreak();
    second.give(json({ items: ["old"] }));
    expect(await rooms).toEqual({ items: ["new"] });
    const promise = failure(client.comment(1, { text: "invented" }));
    startBreak();
    change.give(json({}));
    expect((await promise).code).toBe("interrupted");
    expect(calls).toHaveLength(4);
  });

  it("is not needed if the regular question has already found another person", async () => {
    const old = late();
    const { client, calls, onSession } = setUp(
      json(session(1)),
      json(session(1)),
      old.ask,
      json(session(2, "invented-b")),
      json(session(2, "invented-b")),
    );
    await client.loadSession();
    const promise = failure(client.changePassword(words));
    await vi.waitFor(() => expect(calls.at(-1)?.method).toBe("PUT"));
    await client.loadSession();
    old.give(json(session(1, "invented-old")));
    expect((await promise).code).toBe("interrupted");
    for (const [one] of onSession.mock.calls.slice(2)) expect(one?.user.id).toBe(2);
  });
});

describe("other tabs", () => {
  it("hear of a login, a new password and a logout, but not of a refused one", async () => {
    const { client, onChange } = setUp(
      refusal(401, "wrong_login"),
      json(session()),
      json(session()),
      json(session(1, "invented-b")),
      json(session(1, "invented-b")),
      new Response(null, { status: 204 }),
    );
    const body = { username: "alex", password: "invented" };
    await failure(client.login(body));
    await client.login(body);
    await client.changePassword({ current_password: "invented", new_password: "invented-new" });
    await client.logout();
    expect(onChange.mock.calls).toEqual([["login"], ["password"], ["logout"]]);
  });
});

describe("changes of the session", () => {
  const body = { username: "sam", password: "invented" };
  const words = { current_password: "invented", new_password: "invented-new" };
  const none = () => new Response(null, { status: 204 });

  it("wait for their turn, and then use what is right at that moment", async () => {
    const { client, calls, withLock, wait } = setUp(
      json(session(1)),
      json(session(1, "invented-b")),
      json(session(1, "invented-c")),
      json(session(1, "invented-c")),
      none(),
    );
    await client.loadSession();
    const { give } = wait();
    const both = [client.changePassword(words), client.logout()];
    await new Promise((done) => setTimeout(done, 10));
    expect(calls).toHaveLength(1);
    give();
    await both[0];
    await both[1];
    expect(withLock).toEqual([false, true, true, true, true]);
    expect(calls.map(({ method, token }) => [method, token])).toEqual([
      ["GET", null],
      ["GET", null],
      ["PUT", "invented-b"],
      ["GET", null],
      ["DELETE", "invented-c"],
    ]);
  });

  it.each<[string, (client: Client) => Promise<unknown>]>([
    ["logout", (client) => client.logout()],
    ["new password", (client) => client.changePassword(words)],
  ])("never send a %s in the name of another person", async (_, start) => {
    const old = late();
    const { client, calls, onSession, onChange, startBreak, wait } = setUp(
      json(session(1)),
      old.ask, // the answer comes after a break, so it asks again
      json(session(2, "invented-b")),
    );
    await client.loadSession();
    const { give } = wait();
    const promise = failure(start(client));
    give();
    await vi.waitFor(() => expect(calls).toHaveLength(2));
    startBreak();
    old.give(json(session(1)));
    expect((await promise).code).toBe("interrupted");
    expect(calls.map(({ method }) => method)).toEqual(["GET", "GET", "GET"]);
    expect(onSession).toHaveBeenLastCalledWith(session(2, "invented-b"), false);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("still send a login that waited", async () => {
    const { client, onSession, startBreak, wait } = setUp(json(session(2)));
    const { give } = wait();
    const promise = client.login(body);
    startBreak(); // the other tab is ready
    give();
    await promise;
    expect(onSession).toHaveBeenLastCalledWith(session(2), false);
  });

  it("are like without a connection if they never get their turn", async () => {
    const { client, calls, onChange, wait } = setUp();
    for (const start of [() => client.login(body), client.logout]) {
      const { refuse } = wait();
      const promise = failure(start());
      refuse();
      expect((await promise).code).toBe("network");
    }
    expect([calls, onChange.mock.calls]).toEqual([[], []]);
  });

  it.each([
    ["the rest of the answer was lost", new TypeError("invented")],
    ["the answer makes no sense", new Response("<html>")],
  ])("are found out if %s", async (_, answer) => {
    // The browser already has the new cookie.
    const { client, onSession, onChange } = setUp(answer, json(session(2)));
    expect(await failure(client.login(body))).toBeInstanceOf(ApiError);
    await vi.waitFor(() => expect(onChange.mock.calls).toEqual([["login"]]));
    expect(onSession).toHaveBeenLastCalledWith(session(2), false);
  });

  it("are no reason to hide the other tabs if nothing changed", async () => {
    const { client, calls, onChange } = setUp(
      json(session(1)),
      new TypeError("invented"),
      json(session(1)),
      new TypeError("invented"),
      new TypeError("invented"),
    );
    await client.loadSession();
    for (const count of [3, 5]) {
      expect((await failure(client.login(body))).code).toBe("network");
      await vi.waitFor(() => expect(calls).toHaveLength(count));
    }
    await new Promise((done) => setTimeout(done, 10));
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("errors", () => {
  it("asks who we are if something is suddenly forbidden", async () => {
    const { client, onSession } = setUp(
      json(session(1)),
      refusal(403, "forbidden"),
      json(session(2, "invented-b")),
    );
    await client.loadSession();
    expect((await failure(client.users())).code).toBe("forbidden");
    expect(onSession).toHaveBeenLastCalledWith(session(2, "invented-b"), false);
  });

  it("asks for the session again if the password became temporary", async () => {
    const { client, calls } = setUp(
      json(session()),
      refusal(403, "password_change_required"),
      json(session()),
    );
    await client.loadSession();
    expect((await failure(client.rooms())).code).toBe("password_change_required");
    expect(calls.at(-1)?.path).toBe("/api/session");
  });

  it("carry the fields and the time to wait", async () => {
    const { client } = setUp(
      refusal(422, "invalid", { fields: { password: "too_short" } }),
      refusal(429, "too_many_attempts", {}, { "Retry-After": "840" }),
      refusal(429, "too_many_attempts"),
    );
    const body = { username: "alex", password: "wrong" };
    expect((await failure(client.login(body))).fields).toEqual({ password: "too_short" });
    expect((await failure(client.login(body))).retryAfter).toBe(840);
    expect((await failure(client.login(body))).retryAfter).toBeNull();
  });

  it.each([
    ["no connection", new TypeError("invented"), "network"],
    ["the error page of a proxy", new Response("<html>", { status: 502 }), "unavailable"],
    ["a page instead of data", new Response("<html>"), "unexpected"],
    ["an error without a code", json({ detail: "invented" }, 400), "unexpected"],
    ["null", json(null, 500), "unexpected"],
  ])("understands %s", async (_, answer, code) => {
    const { client } = setUp(answer);
    expect((await failure(client.rooms())).code).toBe(code);
  });

  it("passes on the page of the audit log", async () => {
    const { client, calls } = setUp(
      json({ items: [], next: null }),
      json({ items: [], next: null }),
    );
    await client.auditLog(null);
    await client.auditLog("a&b");
    expect(calls.map((call) => call.path)).toEqual([
      "/api/audit-log",
      "/api/audit-log?before=a%26b",
    ]);
  });
});
