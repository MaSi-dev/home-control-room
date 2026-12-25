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

/** `network`: no answer at all. `unexpected`: an answer that does not follow the contract. */
export type FailureCode = ErrorCode | "network" | "unexpected";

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

/**
 * Why the session is reported. `login`, `logout` and `password` happened in this tab, so other
 * tabs must hear of them. `answer` is only what the server said.
 */
export type SessionReason = "login" | "logout" | "password" | "answer" | "expired";

interface Options {
  fetch: typeof fetch;
  /** The server told us who we are, or that nobody is logged in any more. */
  onSession: (session: Session | null, reason: SessionReason) => void;
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

// The server is in the same home. If it needs longer than this, something is wrong.
const TIMEOUT = 15_000;

export function createClient({ fetch, onSession }: Options) {
  // Only in memory: the token must not be readable after the page is closed.
  let session: Session | null = null;
  /** The newest question who we are, or what a login or logout has answered since. */
  let newest: Promise<Session | null> = Promise.resolve(null);

  function setSession(next: Session | null, reason: SessionReason) {
    // The same object as long as nothing changed, because `request` compares it.
    if (JSON.stringify(next) !== JSON.stringify(session)) session = next;
    onSession(session, reason);
  }

  /** A login, logout or new password. Older questions who we are do not count any more. */
  function decide(next: Session | null, reason: SessionReason) {
    newest = Promise.resolve(next);
    setSession(next, reason);
  }

  async function send<Answer>(method: Method, path: string, body?: unknown): Promise<Answer> {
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
        signal: AbortSignal.timeout(TIMEOUT),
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

  /** Like `send`, but reacts to a lost session, an old CSRF token and a temporary password. */
  async function request<Answer>(method: Method, path: string, body?: unknown): Promise<Answer> {
    const before = session;
    try {
      return await send<Answer>(method, path, body);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      // A late answer to an old request must not end a session that is newer than the request.
      const current = before === session;
      if (error.code === "not_logged_in" && current) decide(null, "expired");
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

  function loadSession(): Promise<Session | null> {
    const mine: Promise<Session | null> = askWhoWeAre().then(
      (answer) => {
        // A late answer must not bring back a person who has logged out in the meantime.
        if (newest !== mine) return newest;
        setSession(answer, answer === null && session ? "expired" : "answer");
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

  async function askWhoWeAre(): Promise<Session | null> {
    try {
      return await send<Session>("GET", "/session");
    } catch (error) {
      if (error instanceof ApiError && error.code === "not_logged_in") return null;
      throw error;
    }
  }

  return {
    loadSession,
    async login(body: LoginRequest) {
      decide(await send<Session>("POST", "/session", body), "login");
    },
    async logout() {
      try {
        await request("DELETE", "/session");
      } catch (error) {
        // Without a session we already are where we wanted to be.
        if (!(error instanceof ApiError) || error.code !== "not_logged_in") throw error;
      }
      decide(null, "logout");
    },
    async changePassword(body: PasswordChangeRequest) {
      decide(await request<Session>("PUT", "/me/password", body), "password");
    },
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
