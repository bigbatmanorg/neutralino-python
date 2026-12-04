// Type declarations for python-bridge.mjs (neutralino-python RPC v1 companion).
// Types describe the protocol; they do not validate at runtime (the module does).

export declare const RPC_EVENT: 'neutralino.sdk.rpc.v1';
export declare const PROTOCOL_VERSION: 1;

export type JSONValue =
  | null
  | boolean
  | number
  | string
  | JSONValue[]
  | { [key: string]: JSONValue };

export type JSONObject = { [key: string]: JSONValue };

export type RpcErrorCode =
  | 'METHOD_NOT_FOUND'
  | 'INVALID_PARAMS'
  | 'BUSY'
  | 'TIMEOUT'
  | 'CANCELLED'
  | 'PROTOCOL_ERROR'
  | 'INTERNAL_ERROR'
  | 'DISCONNECTED'
  | 'UNSUPPORTED'
  | 'STREAM_OVERFLOW'
  | (string & {});

export declare class RpcError extends Error {
  constructor(code: RpcErrorCode, message?: string, details?: JSONValue);
  readonly name: 'RpcError';
  readonly code: RpcErrorCode;
  readonly details?: JSONValue;
}

/** Progress payload sent by Python ctx.progress(...). */
export interface Progress {
  message?: string;
  current?: number;
  total?: number;
  unit?: string;
  [key: string]: JSONValue | undefined;
}

export interface MethodInfo {
  name: string;
  stream: boolean;
  params: string[];
  required: string[];
  schema: JSONObject | null;
  description: string | null;
}

/**
 * RPC bounds. Validated by the constructor (same rules as the Python RpcLimits):
 * unknown keys and non-numbers (booleans included) throw TypeError; values that
 * are not finite, not > 0, above the maximum, or not integers where marked "int"
 * throw RangeError, as do initialCredit > maxCredit and maxChunkBytes >= maxMessageBytes.
 * A key set to undefined keeps its default.
 */
export interface Limits {
  /** int, 1..64 (and <= maxCredit). Default 16. */
  initialCredit: number;
  /** int, 1..64. Default 64. */
  maxCredit: number;
  /** int, 1..64 MiB, < maxMessageBytes. Default 256 KiB. */
  maxChunkBytes: number;
  /** int, 1..64 MiB. Default 4 MiB. */
  maxMessageBytes: number;
  /**
   * int, 1..4096: page handlers Python may run at once (BUSY beyond). Handlers
   * released by cancel, disconnect or dispose but still running count too. Default 32.
   */
  maxActive: number;
  /** int, 1..4096: outgoing calls in flight (BUSY beyond). Default 64. */
  maxPending: number;
  /** ms, > 0 and <= 2147483647. Default 500. */
  handshakeRetryMs: number;
  /** ms, > 0 and <= 2147483647. Default 30000. */
  streamIdleMs: number;
  /** int, 1..1000. Default 64. */
  maxDepth: number;
  /** Rate limit for ctx.progress in page handlers (latest value kept); > 0 and <= 1000. Default 10. */
  progressPerSecond: number;
}

/** Minimal shape of the official Neutralino client the companion uses. */
export interface NeutralinoLike {
  events: {
    on(event: string, handler: (ev: CustomEvent) => void): Promise<unknown>;
    off(event: string, handler: (ev: CustomEvent) => void): Promise<unknown>;
  };
  extensions: {
    dispatch(extensionId: string, event: string, data?: unknown): Promise<unknown>;
    getStats(): Promise<{ loaded: string[]; connected: string[] }>;
  };
}

/** Unknown option keys throw TypeError. */
export interface PythonBackendOptions {
  /** Official client object; defaults to globalThis.Neutralino. */
  neutralino?: NeutralinoLike | undefined;
  /**
   * Default per-call timeout and handshake deadline (ms), > 0 and <= 2147483647
   * (TypeError/RangeError otherwise). Default 30000.
   */
  timeoutMs?: number | undefined;
  limits?: Partial<Limits> | undefined;
}

export interface CallOptions {
  /**
   * Covers waiting for the handshake as well as the call itself. The call
   * settles at this deadline (and on abort or dispose) even if the official
   * extensions.dispatch() never settles. For streams it is the idle timeout.
   * Validated like the constructor's: invoke()/discover() reject and stream()
   * throws a TypeError/RangeError for an invalid value.
   */
  timeoutMs?: number | undefined;
  signal?: AbortSignal | undefined;
  /**
   * Progress is advisory and coalesced: updates may be skipped (a gap is
   * tolerated); stale or duplicate updates are dropped.
   */
  onProgress?: ((progress: Progress | JSONValue) => void) | undefined;
}

export interface StreamOptions extends CallOptions {
  /** Initial credit, int 1..maxCredit (stream() throws RangeError otherwise). Default limits.initialCredit. */
  credit?: number | undefined;
}

/**
 * Async iterable of stream items. `result` resolves to the terminal metadata
 * (Python `ctx.set_result(...)` or a sync generator's return value; null by
 * default) once the stream is consumed to the end; it rejects if the stream
 * fails or the loop is left early.
 */
export interface RpcStream<T = JSONValue> extends AsyncIterable<T> {
  readonly id: string | null;
  readonly result: Promise<JSONValue>;
}

export interface HandlerContext {
  /**
   * Aborted when Python cancels the call, the backend disconnects or the page
   * disposes the bridge. The call is released at once even if the handler
   * ignores it: a later return value, throw or stream item is discarded and
   * never reaches a newer session. JS cannot stop the handler itself, so until
   * it settles it still counts toward limits.maxActive.
   */
  signal: AbortSignal;
  /** Extension id of the calling backend. */
  peer: string;
  /** Send progress to the Python caller. */
  progress(value?: Progress | JSONValue): void;
}

export type Handler = (params: JSONObject, ctx: HandlerContext) =>
  JSONValue | void | Promise<JSONValue | void>;
export type StreamHandler = (params: JSONObject, ctx: HandlerContext) =>
  AsyncIterable<JSONValue> | Promise<AsyncIterable<JSONValue>>;

/**
 * Throws RpcError('PROTOCOL_ERROR') unless value is plain JSON: finite numbers,
 * safe integers (an integral number such as 1.0 is an integer), depth <= maxDepth,
 * and strings and keys without lone UTF-16 surrogates (the runtime cannot parse them).
 */
export declare function checkJson(value: unknown, maxDepth?: number): void;
export declare function validateMessage(message: unknown, limits?: Limits): JSONObject;

export declare class PythonBackend {
  constructor(extensionId: string, options?: PythonBackendOptions);
  readonly backendId: string;
  readonly peerId: string;
  readonly timeoutMs: number;
  readonly limits: Readonly<Limits>;
  readonly session: string | null;
  /**
   * Resolves once the backend accepted this page. Rejects TIMEOUT after
   * timeoutMs (also when the official client never answers), DISCONNECTED on dispose().
   */
  ready(): Promise<void>;
  invoke<T = JSONValue>(name: string, params?: JSONObject | null, options?: CallOptions): Promise<T>;
  stream<T = JSONValue>(name: string, params?: JSONObject | null, options?: StreamOptions): RpcStream<T>;
  /**
   * Fire-and-forget. Resolves once handed to the runtime; rejects TIMEOUT if
   * that takes longer than timeoutMs (handshake included), DISCONNECTED on dispose().
   */
  emit(name: string, params?: JSONObject | null): Promise<void>;
  discover(options?: CallOptions): Promise<MethodInfo[]>;
  cancel(requestId: string): void;
  register(name: string, handler: Handler, options?: { stream?: false | undefined }): () => void;
  register(name: string, handler: StreamHandler, options: { stream: true }): () => void;
  /**
   * Subscribe to a Neutralino event; dispose() removes it too. Unsubscribing
   * before an asynchronous events.on() settled still removes the listener.
   */
  on(event: string, handler: (ev: CustomEvent) => void): () => void;
  off(event: string, handler: (ev: CustomEvent) => void): void;
  /**
   * Stop listening (also listeners still being registered), fail pending calls,
   * abort served calls. Safe to call right after construction. Idempotent.
   */
  dispose(): void;
}
