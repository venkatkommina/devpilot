export interface User {
  id: string;
  login: string;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface Repository {
  id: string;
  owner: string;
  name: string;
  default_branch: string;
  description: string | null;
  html_url: string;
}

export interface TrendingRepository extends Repository {
  user_count: number;
}

// the user's own repositories; `trending` is only on the first page
export interface RepositoryList extends Page<Repository> {
  trending: TrendingRepository[];
}

export type SnapshotStatus = "pending" | "ingesting" | "ready" | "failed";

export interface Snapshot {
  id: string;
  commit_sha: string;
  ref: string;
  status: SnapshotStatus;
  file_count: number | null;
  error: string | null;
  created_at: string;
  ingested_at: string | null;
}

export interface RepositoryDetail extends Repository {
  latest_snapshot: Snapshot | null;
}

export interface ConnectResponse {
  repository: Repository;
  snapshot: Snapshot;
}

export interface Conversation {
  id: string;
  repository_id: string;
  snapshot_id: string;
  commit_sha: string;
  title: string | null;
  created_at: string;
}

export interface Citation {
  path: string;
  start_line: number;
  end_line: number;
  commit_sha: string;
  verified: boolean;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  run_id: string | null;
  citations: Citation[] | null;
  created_at: string;
}

export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "timed_out";

export interface RunSummary {
  id: string;
  status: RunStatus;
  error_code: string | null;
  error_message: string | null;
}

export interface ConversationDetail extends Conversation {
  messages: Message[];
  latest_run: RunSummary | null;
}

export interface ToolCall {
  id: string;
  tool_name: string;
  status: string;
  latency_ms: number | null;
}

export interface Run extends RunSummary {
  conversation_id: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  tool_call_count: number;
  started_at: string | null;
  finished_at: string | null;
  tool_calls: ToolCall[];
}

export interface SubmitResponse {
  message: Message;
  run: { id: string; status: RunStatus };
}
