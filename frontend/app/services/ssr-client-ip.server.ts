import { AsyncLocalStorage } from "node:async_hooks";
import { registerServerClientIpGetter } from "./api.service";

const requestClientIpStorage = new AsyncLocalStorage<string | null>();

// Bind SSR client-IP lookup per async execution context so concurrent requests
// never share or leak another visitor's IP (same reason as the JWT storage).
registerServerClientIpGetter(() => requestClientIpStorage.getStore() ?? null);

/** Execute a server loader/action callback isolated to a single request's client IP. */
export function runWithServerClientIp<T>(clientIp: string | null, fn: () => T): T {
  return requestClientIpStorage.run(clientIp, fn);
}
