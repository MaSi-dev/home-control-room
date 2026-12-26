import { readdir, readFile } from "node:fs/promises";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { extname, join } from "node:path";
import { MockApi } from "./api.ts";

/** Exactly this policy will come from the backend. */
export const POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "connect-src 'self'",
  "manifest-src 'self'",
  "worker-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'none'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".webmanifest": "application/manifest+json",
};

/**
 * Connects the mock API with a Node.js server. The answer waits for `held`, after the work is done
 * and before the browser gets anything, not even the headers.
 */
export async function answerApi(
  api: MockApi,
  request: IncomingMessage,
  response: ServerResponse,
  held?: (method: string, path: string) => Promise<void> | undefined,
) {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  const headers = new Headers();
  for (const [name, value] of Object.entries(request.headers)) headers.set(name, String(value));
  const method = request.method ?? "GET";
  const answer = await api.handle(
    new Request(`http://${request.headers.host}${request.url}`, {
      method,
      headers,
      body: method === "GET" || method === "HEAD" ? null : Buffer.concat(chunks),
    }),
  );
  await held?.(method, request.url ?? "");
  response.writeHead(answer.status, Object.fromEntries(answer.headers));
  response.end(Buffer.from(await answer.arrayBuffer()));
}

/** Serves the production build like the backend will do it, with the mock API. */
export class AppServer {
  readonly api = new MockApi();
  /** The files of the app by their path. A test can change them to make a new version. */
  files = new Map<string, Buffer>();
  /** A test can keep back answers of the API. */
  held?: Parameters<typeof answerApi>[3];
  readonly #folder: string;
  readonly #host: string;
  #server: Server | null = null;
  #port = 0;

  constructor(folder: string, host = "localhost") {
    this.#folder = folder;
    this.#host = host;
  }

  get url() {
    return `http://${this.#host}:${this.#port}`;
  }

  async start(port = this.#port) {
    if (this.files.size === 0) await this.loadFiles();
    const server = createServer((request, response) => {
      // An error here means that the browser went away, or that a test stopped the server.
      this.#answer(request, response).catch(() => response.destroy());
    });
    await new Promise<void>((resolve, reject) => {
      server.once("error", reject);
      server.listen(port, this.#host, resolve);
    });
    this.#server = server;
    this.#port = (server.address() as AddressInfo).port;
  }

  /** From now on nobody answers, like a computer that is turned off. */
  async stop() {
    const server = this.#server;
    this.#server = null;
    if (!server) return;
    const closed = new Promise((resolve) => server.close(resolve));
    server.closeAllConnections();
    await closed;
  }

  get running() {
    return this.#server !== null;
  }

  async loadFiles() {
    this.files.clear();
    const entries = await readdir(this.#folder, { recursive: true, withFileTypes: true });
    for (const entry of entries.filter((one) => one.isFile())) {
      const file = join(entry.parentPath, entry.name);
      const path = file.slice(this.#folder.length).replaceAll("\\", "/");
      this.files.set(path, await readFile(file));
    }
  }

  async #answer(request: IncomingMessage, response: ServerResponse) {
    const { pathname } = new URL(request.url ?? "/", this.url);
    if (pathname.startsWith("/api/")) return answerApi(this.api, request, response, this.held);
    const path = pathname === "/" ? "/index.html" : pathname;
    const file = this.files.get(path);
    const cache = path.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "no-cache";
    response.writeHead(file ? 200 : 404, {
      "Content-Type": (file && TYPES[extname(path)]) ?? "text/plain",
      "Cache-Control": file ? cache : "no-store",
      "Content-Security-Policy": POLICY,
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    });
    response.end(file ?? "Not found");
  }
}
