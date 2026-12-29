export type IndexState = "queued" | "building" | "failed" | "ready" | "outdated";

export interface BookStatus {
  id: string;
  title: string;
  author: string;
  chapter_count: number;
  has_cover: number;
  progress_chapter: number;
  progress_offset: number;
  progress_revision: number;
  index_version: number;
  total: number;
  indexed: number;
  index_state: IndexState;
  index_error: string | null;
}

export interface ChapterEntry {
  number: number;
  title: string;
  group_title: string;
  length: number;
}

export interface BookContents extends BookStatus {
  chapters: ChapterEntry[];
}

export interface Paragraph {
  start: number;
  end: number;
  text: string;
}

export interface ChapterBody extends ChapterEntry {
  paragraphs: Paragraph[];
}

export interface ReadingPosition {
  chapter: number;
  offset: number;
}

export interface PassageEnd {
  chapter: number;
  end: number;
}

export interface PassageLocation extends PassageEnd {
  start: number;
}

export interface TracePassage extends PassageLocation {
  block: number;
  rank?: number;
  score?: number;
}

export type EvidenceSource = "recent" | "retrieved";

export interface Evidence extends TracePassage {
  number: number;
  text: string;
  sources: EvidenceSource[];
}

export type SearchRoute = "keywords" | "bm25" | "vector" | "reranked";

export const SEARCH_ROUTES: ReadonlyArray<readonly [SearchRoute, string]> = [
  ["keywords", "完整关键词召回"],
  ["bm25", "BM25 召回"],
  ["vector", "向量召回"],
  ["reranked", "BGE 重排"],
];

export interface ToolDetails extends Partial<Record<SearchRoute, TracePassage[]>> {
  read_count?: number;
  read_chars?: number;
  max_chars?: number;
}

export interface ToolRecord {
  tool: string;
  arguments: Record<string, unknown>;
  evidence: number[];
  details: ToolDetails;
  error?: string;
}

export interface BudgetUsage {
  used: number;
  limit: number;
}

export interface RetrievalTrace {
  calls: ToolRecord[];
  model_requests: number;
  call_count: number;
  budgets: Record<string, BudgetUsage>;
}

export interface ConversationTurn {
  question: string;
  answer: string;
  boundary: ReadingPosition;
}

export interface AnswerSummary {
  answer: string;
  evidence: Evidence[];
  missing_evidence: boolean;
  boundary: ReadingPosition;
}

export interface AskResponse extends AnswerSummary {
  retrieval: RetrievalTrace;
}

export interface PendingQuestion {
  question: string;
}

export interface AnswerTurn extends AnswerSummary, PendingQuestion {
  retrieval: RetrievalTrace | null;
  id: string;
}

export interface AnswerNotice {
  note: string;
  error?: boolean;
}

export interface BookConversation {
  turns: AnswerTurn[];
  notice: AnswerNotice | null;
}

export interface Account { id: number; username: string }

export interface AvailableModel {
  id: number;
  name: string;
  provider_name: string;
}

export interface PersonalProfile {
  id: number;
  version: string;
  base_url: string;
  model: string;
  suffix: string;
}

export type Choice =
  | { source: "platform"; model_id: number }
  | { source: "personal"; profile_version: string };

export interface Task {
  id: string;
  conversation_id: string;
  state: "queued" | "retrieving" | "generating" | "staged" | "completed" | "failed" | "cancelled" | "uncertain";
  error?: string;
  question: string;
  result?: AnswerSummary | AskResponse | null;
  boundary: ReadingPosition;
  progress_revision: number;
}

export interface CitationOrigin {
  chapter: ChapterBody;
  scrollTop: number;
  assistantOpen: boolean;
}

export interface FeedbackMessage {
  message: string;
  error: boolean;
}
