export type DiscussionVisibility = "public" | "private";

export type DiscussionStatus =
  | "queued"
  | "running"
  | "completed"
  | "stopped"
  | "paused_no_model"
  | "failed";

export type AuthorType = "human" | "inhabitant";

export type MessagePhase = "question" | "initial" | "social" | "human";

export type ConversationScope =
  | "general_discussion"
  | "direct_mention"
  | "branch_reply";

export interface DiscussionMessage {
  id: string;
  discussion_id: string;
  sequence_number: number;
  author_handle: string;
  author_type: AuthorType;
  content: string;
  phase: MessagePhase;
  created_at: string;
  author_id?: string | null;
  visibility?: DiscussionVisibility;
  event_type?: string;
  reply_to_message_id?: string | null;
  thread_id?: string | null;
  addressed_agent_ids?: string[];
  recipient_agent_ids?: string[];
  conversation_scope?: ConversationScope;
}

export interface DiscussionSummary {
  id: string;
  question: string;
  visibility: DiscussionVisibility;
  status: DiscussionStatus;
  created_at: string;
  updated_at: string;
  comment_count?: number;
}

export interface DiscussionDetail extends DiscussionSummary {
  notice: string | null;
  error: string | null;
  messages: DiscussionMessage[];
  available_handles: string[];
  last_event_seq?: number;
}

export interface DiscussionListResponse {
  items: DiscussionSummary[];
}

export interface ProvidersStatus {
  local_available: boolean;
  local_models: string[];
  free_cloud_providers: string[];
  active_default_model: string | null;
  fallback_active: boolean;
  fallback_notice: string | null;
  zero_cost_enforced: true;
  ollama_reachable?: boolean;
  configured_local_model?: string | null;
  configured_local_model_available?: boolean;
  cloud_private_allowed?: boolean;
}

export interface InhabitantCommunicationStyle {
  formality: string;
  typical_length: string;
  rhythm_note: string;
  epistemic_style: string;
}

export interface InhabitantProfile {
  handle: string;
  display_name: string;
  occupation: string;
  is_synthetic_ai: true;
  expertise: string[];
  interests: string[];
  core_values: string[];
  knowledge_gaps: string[];
  communication_style: InhabitantCommunicationStyle;
}

export interface InhabitantListResponse {
  items: InhabitantProfile[];
}

export interface PublicBeliefSummary {
  topic_key: string;
  stance: number;
  certainty: number;
  rationale: string;
  source: "baseline" | "public_discussion";
  evidence_count: number;
  updated_at: string;
}

export interface PublicOpinionEvolutionEntry {
  discussion_id: string | null;
  topic_key: string;
  previous_stance: number;
  new_stance: number;
  previous_certainty: number;
  new_certainty: number;
  stance_changed: boolean;
  explanation: string;
  recorded_at: string;
}

export interface PublicEpisodicMemorySummary {
  memory_id: string;
  discussion_id: string;
  discussion_question: string;
  topic_key: string;
  summary: string;
  keywords: string[];
  importance: number;
  created_at: string;
}

export interface PublicSemanticMemorySummary {
  semantic_id: string;
  topic_key: string;
  conclusion: string;
  confidence: number;
  supporting_episode_count: number;
  importance: number;
  updated_at: string;
}

export interface PublicRelationshipSummary {
  target_handle: string;
  familiarity: number;
  trust: number;
  respect: number;
  affinity: number;
  interaction_count: number;
  last_interaction_at: string;
  notes: string[];
}

export interface InhabitantPublicState {
  handle: string;
  display_name: string;
  is_synthetic_ai: true;
  beliefs: PublicBeliefSummary[];
  opinion_evolution: PublicOpinionEvolutionEntry[];
  episodic_memories: PublicEpisodicMemorySummary[];
  semantic_memories: PublicSemanticMemorySummary[];
  relationships: PublicRelationshipSummary[];
}

export interface TypingEventPayload {
  handle: string;
  is_typing: boolean;
}

export interface NoticeEventPayload {
  notice: string | null;
}

export interface StatusEventPayload {
  status: DiscussionStatus;
  error?: string | null;
  reason?: string;
}

export interface PausedEventPayload {
  error?: string | null;
  status?: DiscussionStatus;
  reason?: string;
}

export interface CompletedEventPayload {
  status: "completed" | "stopped";
  error?: string | null;
  reason?: string;
}
