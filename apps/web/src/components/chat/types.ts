/**
 * Chat domain types.
 *
 * Honesty rules encoded in this file (see AGENTS.md "Absolute Truth in Testing"):
 *  - `confidence` is only ever populated from a real backend number (SSE `intent`
 *    event or a response `confidence` field). Never synthesised client-side.
 *  - `ToolCall.latencyMs` is only populated from a real backend duration. When the
 *    backend does not report one the field is `undefined` and the UI omits it. A
 *    placeholder number is a lie told to the user in a monospace font.
 *  - `MessageStatus` distinguishes "the client stopped waiting" from "the run
 *    finished". Collapsing those is how you end up telling a user a workflow is
 *    "in progress" when the client simply ran out of poll attempts.
 */

export type MessageRole = 'user' | 'agent';

/**
 * `background` means: the client stopped polling but the workflow is still live
 * server-side. That is a real, distinct state and must not be rendered as
 * "complete" or "in progress".
 */
export type MessageStatus = 'streaming' | 'complete' | 'error' | 'stopped' | 'background';

export type ToolCallStatus = 'running' | 'done' | 'error';

export interface ToolCall {
  name: string;
  status: ToolCallStatus;
  kind: 'tool' | 'sub_agent';
  /** Real duration from the backend. `undefined` when not reported. Never invented. */
  latencyMs?: number;
}

export interface Citation {
  title: string;
  uri?: string;
  score?: number;
  excerpt?: string;
  pageOrSection?: string;
}

export type ProposalStatus = 'pending' | 'approved' | 'rejected' | 'expired' | 'error';

export interface Proposal {
  title: string;
  detail?: string;
  requiresApproval: boolean;
  approvalId?: string;
  status: ProposalStatus;
}

export interface PlanSubtask {
  taskId?: string;
  title: string;
  agentAssigned: string;
  capabilityRequired?: string;
  dependencies?: string[];
}

export interface ExecutionPlan {
  planId?: string;
  goalSummary?: string;
  subtasks: PlanSubtask[];
  /** Backend `is_sequential` is snake_case; responses are not key-transformed by the SSE parser. */
  sequential?: boolean;
}

export type PhaseKind =
  'plan' | 'act' | 'observe' | 'reflect' | 'qa' | 'supervisor' | 'approval' | 'error';

/**
 * One entry in the visible reasoning trace. The backend emits `act`, `observe`,
 * `reflect` and `qa` events; the previous UI dropped all four and showed a static
 * "Thinking · routing + QA" string instead.
 */
export interface PhaseEvent {
  kind: PhaseKind;
  label: string;
  detail?: string;
  at: string;
  ok?: boolean;
  issues?: string[];
}

export interface Attachment {
  id: string;
  name: string;
  /** Storage path returned by `POST /documents`, when the upload succeeded. */
  path?: string;
  sizeBytes?: number;
  stored: boolean;
  error?: string;
}

export type ModelTier = 'fast' | 'balanced' | 'powerful';
export type ModelProvider =
  | 'openai'
  | 'anthropic'
  | 'groq'
  | 'google'
  | 'ollama'
  | 'typesafe'
  | 'openrouter'
  | 'mistral'
  | 'custom';
export type ModelStatus = 'ready' | 'byok_required' | 'degraded';
export type ProviderConnectionStatus = 'connected' | 'error' | 'missing_key';

export interface ProviderConnectionInfo {
  id: string;
  label: string;
  status: ProviderConnectionStatus;
  source?: string | null;
  modelCount: number;
  error?: string | null;
  checkedAt?: string | null;
}

export type CognitiveSystemRole = 'system1' | 'system2' | 'byok';
export type ReasoningEffort = 'auto' | 'low' | 'medium' | 'high';

export interface ModelOption {
  id: string;
  name: string;
  provider: ModelProvider | string;
  tier: ModelTier;
  maxTokens?: number | null;
  costPer1kInput?: number | null;
  costPer1kOutput?: number | null;
  pricingKnown?: boolean;
  isFree?: boolean;
  inputCostPer1m?: number;
  outputCostPer1m?: number;
  description?: string;
  isDefault?: boolean;
  contextWindow?: number;
  healthStatus?: string;
  isActive?: boolean;
  status?: ModelStatus;
  cognitiveRole?: CognitiveSystemRole;
  systemRole?: CognitiveSystemRole;
  supportsReasoningEffort?: boolean;
  supportsTools?: boolean | null;
  isCustom?: boolean;
  isPlatformManaged?: boolean;
  source?: string | null;
  badge?: string;
}

export interface TokenUsageStats {
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  costUsd?: number;
  latencyMs?: number;
  contextWindowLimit?: number;
  contextPercent?: number;
}

export interface GroundingMemoryItem {
  id: string;
  title: string;
  score?: number;
  type?: string;
  snippet: string;
}

export interface GroundingDossier {
  model?: string;
  provider?: string;
  cognitiveHighway?: 'system1' | 'system2' | 'byok';
  temperature?: number;
  systemTokens?: number;
  contextTokens?: number;
  historyTokens?: number;
  outputTokens?: number;
  totalTokens?: number;
  recalledMemories?: GroundingMemoryItem[];
  authoritativeDocuments?: Array<{ id: string; title: string; path?: string }>;
  injectedProfile?: {
    targetRole?: string;
    skillsCount?: number;
    constraintsCount?: number;
  };
  xmlFencingVerified?: boolean;
  overrideMarkersNeutralized?: boolean;
  memories?: any[];
  contextTokenEstimate?: number;
}

export interface ParallelAgentOutput {
  agent: string;
  status: 'streaming' | 'completed' | 'error';
  tokens: string;
  phase?: string;
  latencyMs?: number;
  summary?: string;
  error?: string;
}

export interface ChatMessage {
  id: string;
  role: MessageRole;
  text: string;
  timestamp: string;
  status: MessageStatus;
  /** Id of the user message this agent message answers. Enables correct retry/regenerate. */
  replyTo?: string;
  agentName?: string;
  /** Backend-reported only. See file header. */
  confidence?: number;
  toolCalls?: ToolCall[];
  citations?: Citation[];
  proposals?: Proposal[];
  questions?: string[];
  actionChips?: string[];
  attachments?: Attachment[];
  plan?: ExecutionPlan;
  phases?: PhaseEvent[];
  parallelOutputs?: Record<string, ParallelAgentOutput>;
  model?: string;
  squad?: string[];
  isPinnedToMemory?: boolean;
  pinnedMemoryId?: string;
  error?: { message: string; code?: string };
  /** Client-measured round trip. Reset when falling back off a failed stream. */
  latencyMs?: number;
  highway?: string;
  s1LatencyMs?: number;
  s2LatencyMs?: number;
  /** Temporal workflow id when this turn ran durably. */
  workflowId?: string;
  edited?: boolean;
  tokenUsage?: TokenUsageStats;
  groundingDossier?: GroundingDossier;
  fallbackNotice?:
    | string
    | {
        requestedModel?: string;
        activeModel?: string;
        reason?: string;
      };
  isCompactedSummary?: boolean;
  metadata?: {
    grounded_in_memory?: boolean;
    [key: string]: unknown;
  };
}

export interface Thread {
  id: string;
  /** Stable React/UI key preserved across client -> server id promotion (`remapThreadId`). */
  clientKey?: string;
  title: string;
  agentName?: string;
  createdAt: string;
  updatedAt: string;
  /** Authoritative count from the conversation list endpoint before messages are loaded. */
  messageCount?: number;
  messages: ChatMessage[];
}

export interface ChatSkill {
  id?: string | null;
  name: string;
  slug: string;
  description: string;
  triggers?: string[];
  enabled: boolean;
  requiredScope?: string | null;
}

export interface SlashCommand {
  trigger: string;
  desc: string;
  description?: string;
  agent: string;
  /**
   * Tailwind class from the backend `AGENT_COLOR_PALETTE`. The backend is the
   * single source of truth for agent colour; the frontend previously kept a
   * byte-for-byte duplicate of the Python dict, which is guaranteed to drift.
   */
  color?: string;
  isSkill?: boolean;
  skillSlug?: string;
}

export interface MentionTarget {
  name: string;
  mission: string;
  color?: string;
  kind?: 'agent' | 'skill';
  slug?: string;
}

export const MAX_INPUT_LENGTH = 10000;
export const MAX_THREADS = 20;
export const MAX_MESSAGES_PER_THREAD = 200;
export const NEAR_BOTTOM_PX = 120;
export const DURABLE_POLL_INTERVAL_MS = 1500;
export const DURABLE_MAX_POLLS = 40;
