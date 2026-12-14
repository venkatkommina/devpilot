export type ErrorKind =
  | "invalid-access-key"
  | "not-signed-in"
  | "rate-limited"
  | "daily-budget-exhausted"
  | "user-budget-exhausted"
  | "too-many-active-runs"
  | "run-already-active"
  | "network"
  | "other";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly type: string,
    readonly title: string,
    readonly detail: string,
    readonly retryAfter: number | null = null,
  ) {
    super(detail || title);
    this.name = "ApiError";
  }

  get kind(): ErrorKind {
    if (this.status === 0) return "network";
    const known: ErrorKind[] = [
      "invalid-access-key",
      "not-signed-in",
      "rate-limited",
      "daily-budget-exhausted",
      "user-budget-exhausted",
      "too-many-active-runs",
      "run-already-active",
    ];
    return known.find((kind) => this.type === `/problems/${kind}`) ?? "other";
  }
}

export interface Notice {
  title: string;
  message: string;
}

function wait(seconds: number | null): string {
  if (seconds === null) return "a little while";
  if (seconds < 90) return `${Math.max(1, Math.ceil(seconds))} seconds`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} minutes`;
  return `${Math.round(seconds / 3600)} hours`;
}

export function describeError(error: unknown): Notice {
  if (!(error instanceof ApiError)) {
    return { title: "Something went wrong", message: "An unexpected error occurred." };
  }
  switch (error.kind) {
    case "network":
      return {
        title: "Can't reach the server",
        message: "Check your connection. The server may also be waking up; try again in a minute.",
      };
    case "invalid-access-key":
      return { title: "Access key not accepted", message: "Enter a valid access key." };
    case "not-signed-in":
      return { title: "Signed out", message: "Sign in again to continue." };
    case "rate-limited":
      return {
        title: "Too many requests",
        message: `Slow down and try again in ${wait(error.retryAfter)}.`,
      };
    case "daily-budget-exhausted":
      return {
        title: "Daily budget used up",
        message: `This demo's daily model budget is spent. It resets in ${wait(error.retryAfter)} (midnight UTC).`,
      };
    case "user-budget-exhausted":
      return {
        title: "Your daily budget is used up",
        message: `You've used your tokens for today. They reset in ${wait(error.retryAfter)} (midnight UTC).`,
      };
    case "too-many-active-runs":
      return {
        title: "Too many questions running",
        message: "Wait for one of your questions to finish, or cancel it, before asking another.",
      };
    case "run-already-active":
      return {
        title: "A question is already running",
        message: "Wait for it to finish, or cancel it, before asking another.",
      };
    default:
      if (error.type === "/problems/llm-not-configured") {
        return {
          title: "No model configured",
          message: "The server has no language model configured.",
        };
      }
      if (error.status >= 500) {
        return { title: "Server error", message: error.detail || "The server failed. Try again." };
      }
      return { title: error.title || "Request failed", message: error.detail };
  }
}

const RUN_FAILURES: Record<string, string> = {
  cancelled: "You cancelled this question.",
  timeout: "The question took too long and was stopped. Try a narrower one.",
  llm_error: "The language model returned an error. Try again.",
  llm_rate_limited: "The model provider is rate limiting requests. Try again shortly.",
  llm_auth_error: "The server's model credentials were rejected.",
  mcp_unavailable: "The repository tools are unavailable right now. The server may be waking up.",
  interrupted: "The server restarted while answering. Ask again.",
  orphaned: "The server restarted while answering. Ask again.",
  internal_error: "The run failed unexpectedly.",
};

export function describeRunFailure(status: string, code: string | null): Notice {
  const title =
    status === "cancelled" ? "Cancelled" : status === "timed_out" ? "Timed out" : "Run failed";
  const message =
    (code && RUN_FAILURES[code]) ||
    (status === "timed_out" ? RUN_FAILURES.timeout : "The run failed.");
  return { title, message };
}
