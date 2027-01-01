import { TIMEOUT } from "../lib/alone.ts";
import type {
  AuditEntry,
  CommentRequest,
  ErrorBody,
  ErrorCode,
  History,
  HistoryRange,
  HumidityLimits,
  LoginRequest,
  Page,
  PasswordChangeRequest,
  PasswordResetRequest,
  PersonList,
  ReopenRequest,
  Room,
  RoomList,
  Session,
  Ticket,
  TicketChangeRequest,
  TicketState,
  TicketWithHistory,
  User,
  UserChangeRequest,
  UserCreateRequest,
  UserList,
} from "./types.ts";

/**
 * `network`: no answer at all. `unexpected`: an answer that does not follow the contract.
 * `interrupted`: there was a break before the answer, so it does not count.
 */
export type FailureCode = ErrorCode | "network" | "unexpected" | "interrupted";

export class ApiError extends Error {
  readonly code: FailureCode;
  readonly fields: Record<string, string>;
  /** Seconds, only for `too_many_attempts`. */
  readonly retryAfter: number | null;

  constructor(
    code: FailureCode,
    fields: Record<string, string> = {},
    retryAfter: number | null = null,
  ) {
    super(code);
    this.name = "ApiError";
    this.code = code;
    this.fields = fields;
    this.retryAfter = retryAfter;
  }
}

/** What this tab did with the session. */
export type SessionChange = "login" | "logout" | "password";

interface Options {
  fetch: typeof fetch;
  /** Does this while no other tab changes the session, or fails without doing it. */
  alone: <Result>(work: (signal: AbortSignal) => Promise<Result>) => Promise<Result>;
  /** Counts the breaks. An answer to a question from before the last break never counts. */
  period: () => number;
  /** The server told us who we are, or that nobody is logged in, or not any more: `expired`. */
  onSession: (session: Session | null, expired: boolean) => void;
  /**
   * Other tabs must hear of this. After a break or a lost answer, it is only possible that it has
   * happened. It is called before the work in `alone` ends, so the next tab mostly knows it before
   * its own turn. But the browser does not promise this, and a message can also come later.
   */
  onChange: (change: SessionChange) => void;
}

/** Such an answer to a login says for sure that nobody is logged in now, see docs/api.md. */
const REFUSED_LOGIN: readonly FailureCode[] = ["wrong_login", "too_many_attempts", "invalid"];

/** After these, nobody knows whether the server did what it was asked. */
const UNCLEAR: readonly FailureCode[] = ["interrupted", "network", "unexpected", "unavailable"];

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export function createClient({ fetch, alone, period, onSession, onChange }: Options) {
  // Only in memory: the token must not be readable after the page is closed.
  let session: Session | null = null;
  /** The newest question who we are, or what a login or logout has answered since. */
  let newest: Promise<Session | null> = Promise.resolve(null);
  /**
   * The last login of this tab, until the server has said what came of it. Whoever wants to log in
   * must not see the page of the person before. So while it waits or runs, nobody is logged in
   * here, and after a login without a clear answer only the person who wanted it can be.
   */
  let attempt: { username: string; runs: boolean } | null = null;

  function setSession(answer: Session | null, expired: boolean) {
    const isOther = attempt && (attempt.runs || attempt.username !== answer?.user.username);
    const next = isOther ? null : answer;
    if (next) attempt = null;
    // The same object as long as nothing changed, because `request` compares it.
    if (JSON.stringify(next) !== JSON.stringify(session)) session = next;
    onSession(session, expired);
  }

  /** Something other than a question who we are has told us. Older questions do not count. */
  function decide(next: Session | null, expired: boolean) {
    newest = Promise.resolve(next);
    setSession(next, expired);
  }

  /**
   * The only way to the server. So no answer from before a break, good or bad, gets any further,
   * whatever the request was. But it always waits for the answer, see `alone`.
   */
  async function send<Answer>(
    method: Method,
    path: string,
    body?: unknown,
    signal?: AbortSignal,
  ): Promise<Answer> {
    const asked = period();
    const [result] = await Promise.allSettled([exchange<Answer>(method, path, body, signal)]);
    if (asked !== period()) throw new ApiError("interrupted");
    if (result.status === "rejected") throw result.reason;
    return result.value;
  }

  async function exchange<Answer>(
    method: Method,
    path: string,
    body?: unknown,
    signal = AbortSignal.timeout(TIMEOUT),
  ): Promise<Answer> {
    const headers = new Headers({ Accept: "application/json" });
    if (body !== undefined) headers.set("Content-Type", "application/json");
    if (method !== "GET" && session) headers.set("X-CSRF-Token", session.csrf_token);
    let response: Response;
    let text: string;
    try {
      response = await fetch(`/api${path}`, {
        method,
        headers,
        body: body === undefined ? null : JSON.stringify(body),
        credentials: "same-origin",
        cache: "no-store",
        signal,
      });
      text = await response.text();
    } catch {
      throw new ApiError("network");
    }
    if (response.ok) {
      if (response.status === 204) return undefined as Answer;
      try {
        return JSON.parse(text) as Answer;
      } catch {
        throw new ApiError("unexpected");
      }
    }
    throw toError(response, text);
  }

  /** Reading can simply be repeated after a break. A change could then happen twice. */
  function request<Answer>(method: Method, path: string, body?: unknown): Promise<Answer> {
    const ask = () => requestOnce<Answer>(method, path, body);
    return method === "GET" ? repeated(ask) : ask();
  }

  async function repeated<Answer>(ask: () => Promise<Answer>): Promise<Answer> {
    while (true) {
      try {
        return await ask();
      } catch (error) {
        if (!isInterrupted(error)) throw error;
      }
    }
  }

  /** Like `send`, but reacts to a lost session, an old CSRF token and a temporary password. */
  async function requestOnce<Answer>(
    method: Method,
    path: string,
    body?: unknown,
  ): Promise<Answer> {
    const [before, question] = [session, newest];
    try {
      return await send<Answer>(method, path, body);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      // A late answer to an old request must not end a session that is newer than the request.
      const current = before === session;
      // And if there is a newer question who we are, only its answer counts.
      if (error.code === "not_logged_in" && current && question === newest) decide(null, true);
      // Then the session is not the one we know: another role, or even another person.
      const surprise = error.code === "password_change_required" || error.code === "forbidden";
      if (surprise && current) await loadSession();
      if (error.code === "csrf" && before) {
        // Another tab logged in again and got a new token. The server refused the request
        // before doing anything, so it is safe to send it once more, but only as the same user.
        const fresh = current ? await loadSession() : session;
        if (fresh?.user.id === before.user.id) return send<Answer>(method, path, body);
      }
      throw error;
    }
  }

  function loadSession(signal?: AbortSignal): Promise<Session | null> {
    const mine: Promise<Session | null> = askWhoWeAre(signal).then(
      (answer) => {
        // A late answer must not bring back a person who has logged out in the meantime.
        if (newest !== mine) return newest;
        setSession(answer, answer === null && session !== null);
        return session;
      },
      (error) => {
        if (newest !== mine) return newest;
        throw error;
      },
    );
    newest = mine;
    return mine;
  }

  async function askWhoWeAre(signal?: AbortSignal): Promise<Session | null> {
    try {
      return await send<Session>("GET", "/session", undefined, signal);
    } catch (error) {
      if (error instanceof ApiError && error.code === "not_logged_in") return null;
      throw error;
    }
  }

  /**
   * The server first ends the session of this browser, whatever comes of the login. So only its
   * answer decides, and no question or message in the meantime.
   */
  async function login(body: LoginRequest): Promise<void> {
    decide(null, false);
    const mine = { username: body.username.toLowerCase(), runs: true };
    attempt = mine;
    const end = (next: Session | null) => {
      mine.runs = false;
      if (attempt === mine) attempt = null;
      decide(next, false);
      onChange(next ? "login" : "logout");
    };
    let isSent = false;
    try {
      await alone(async (signal) => {
        isSent = true;
        try {
          end(await send<Session>("POST", "/session", body, signal));
        } catch (error) {
          if (error instanceof ApiError && REFUSED_LOGIN.includes(error.code)) end(null);
          // Nobody knows what came of it. The browser can even have the new cookie already.
          else if (attempt === mine) onChange("login");
          throw error;
        }
      });
    } catch (error) {
      mine.runs = false;
      if (attempt === mine) {
        const asked = loadSession().catch(() => {});
        if (isInterrupted(error)) await asked;
      }
      throw isSent ? error : new ApiError("network"); // it never got its turn
    }
  }

  /** Changes the cookie of all tabs for the person who is logged in. `ask` returns the session. */
  async function change(
    what: "logout" | "password",
    ask: (signal: AbortSignal) => Promise<Session | null>,
  ): Promise<void> {
    const person = session?.user.id;
    let step: "waiting" | "checking" | "asking" = "waiting";
    try {
      await alone(async (signal) => {
        step = "checking";
        // While this waited, another tab can have changed everything. This belongs to the person
        // who wanted it, and needs the new CSRF token.
        const now = await repeated(() => loadSession(signal));
        if (now && now.user.id !== person) throw new ApiError("interrupted");
        const before = session?.user.id;
        step = "asking";
        const next = await ask(signal).catch((error) => {
          if (isUnclear(error)) onChange(what);
          throw error;
        });
        // Without a break, the regular question can also have found another person.
        if (next && before !== session?.user.id) {
          onChange(what);
          throw new ApiError("interrupted");
        }
        decide(next, false);
        onChange(what);
      });
    } catch (error) {
      if (step === "waiting") throw new ApiError("network"); // it never got its turn
      if (step === "asking" && isUnclear(error)) {
        // The other tabs know already that they must ask, and this one must too.
        const asked = loadSession().catch(() => {});
        if (isInterrupted(error)) await asked;
      }
      throw error;
    }
  }

  async function endSession(signal: AbortSignal): Promise<null> {
    try {
      await send("DELETE", "/session", undefined, signal);
    } catch (error) {
      // Without a session we already are where we wanted to be.
      if (!(error instanceof ApiError) || error.code !== "not_logged_in") throw error;
    }
    return null;
  }

  return {
    loadSession: () => loadSession(),
    login,
    /** Whether a login of this tab waits or runs. */
    isLoggingIn: () => attempt?.runs ?? false,
    logout: () => change("logout", endSession),
    changePassword: (body: PasswordChangeRequest) =>
      change("password", (signal) => send<Session>("PUT", "/me/password", body, signal)),
    rooms: () => request<RoomList>("GET", "/rooms"),
    history: (room: number, range: HistoryRange) =>
      request<History>("GET", `/rooms/${room}/history?range=${range}`),
    setLimits: (room: number, body: HumidityLimits) =>
      request<Room>("PUT", `/rooms/${room}/limits`, body),
    tickets: (state: TicketState, before: string | null) =>
      request<Page<Ticket>>("GET", `/tickets?state=${state}${beforeText("&", before)}`),
    ticket: (id: number) => request<TicketWithHistory>("GET", `/tickets/${id}`),
    changeTicket: (id: number, body: TicketChangeRequest) =>
      request<TicketWithHistory>("PATCH", `/tickets/${id}`, body),
    comment: (id: number, body: CommentRequest) =>
      request<TicketWithHistory>("POST", `/tickets/${id}/comments`, body),
    reopenTicket: (id: number, body: ReopenRequest) =>
      request<TicketWithHistory>("POST", `/tickets/${id}/reopen`, body),
    people: () => request<PersonList>("GET", "/people"),
    users: () => request<UserList>("GET", "/users"),
    createUser: (body: UserCreateRequest) => request<User>("POST", "/users", body),
    changeUser: (id: number, body: UserChangeRequest) =>
      request<User>("PATCH", `/users/${id}`, body),
    resetPassword: (id: number, body: PasswordResetRequest) =>
      request<void>("PUT", `/users/${id}/password`, body),
    auditLog: (before: string | null) =>
      request<Page<AuditEntry>>("GET", `/audit-log${beforeText("?", before)}`),
  };
}

function isInterrupted(error: unknown): boolean {
  return error instanceof ApiError && error.code === "interrupted";
}

/**
 * Whether a change can still have worked. The browser can even have the new cookie already, if only
 * the rest of the answer was lost.
 */
function isUnclear(error: unknown): boolean {
  return error instanceof ApiError && UNCLEAR.includes(error.code);
}

/** Where the next page of a list begins. */
function beforeText(sign: "?" | "&", before: string | null): string {
  return before === null ? "" : `${sign}before=${encodeURIComponent(before)}`;
}

export type Client = ReturnType<typeof createClient>;

function toError(response: Response, text: string): ApiError {
  let body: Partial<ErrorBody>;
  try {
    body = JSON.parse(text) as Partial<ErrorBody>;
  } catch {
    // Not from our backend, for example the error page of a proxy.
    return new ApiError(response.status >= 500 ? "unavailable" : "unexpected");
  }
  if (!body?.error?.code) return new ApiError("unexpected");
  const seconds = Number(response.headers.get("Retry-After") ?? Number.NaN);
  return new ApiError(
    body.error.code,
    body.error.fields ?? {},
    Number.isFinite(seconds) ? seconds : null,
  );
}
