'use client';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { JSX } from 'react';
import {
  AlertTriangleIcon,
  BrainIcon,
  CheckIcon,
  ChevronDownIcon,
  CpuIcon,
  DatabaseIcon,
  FileTextIcon,
  SearchIcon,
  UsersIcon,
  XIcon,
  ZapIcon,
} from '@vaeloom/ui-kit';
import { useAppMode } from '@/hooks/useAppMode';
import { ChatMarkdown } from './ChatMarkdown';
import { ParallelAgentStreamCard } from './ParallelAgentStreamCard';
import { GroundingDossierModal } from './GroundingDossierModal';
import type { Attachment, ChatMessage, ExecutionPlan, PhaseEvent, ProposalStatus } from './types';

export interface ChatMessageItemProps {
  message: ChatMessage;
  /** Tailwind `bg-*` class for the avatar dot. Supplied by the caller because the
   *  backend `AGENT_COLOR_PALETTE` is the source of truth for agent colour. */
  agentColor: string;
  onCopy: (messageId: string) => void;
  onRetry: (messageId: string) => void;
  onEdit: (messageId: string, text: string) => void;
  onDelete: (messageId: string) => void;
  onDecide: (messageId: string, index: number, decision: 'approve' | 'reject') => void;
  onSend: (text: string) => void;
  onPinToMemory?: (messageId: string) => void;
}

const COPY_FEEDBACK_MS = 1500;

function fmtTime(iso: string): string {
  const normalized =
    iso && !/(Z|[+-]\d{2}:?\d{2})$/i.test(iso) && iso.includes('T') ? `${iso}Z` : iso;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function fmtBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** `resume_agent` -> `resume agent`. The old renderer replaced only the first
 *  underscore, so every name after the first kept its snake_case. */
function agentLabel(name?: string): string {
  return (name || 'assistant').replace(/_/g, ' ');
}

function isProposalResolved(status: ProposalStatus): boolean {
  return status === 'approved' || status === 'rejected' || status === 'expired';
}

export interface GroundedContextInfo {
  context: string;
  content: string;
  hasDocuments: boolean;
  hasMemories: boolean;
}

function parseGroundedContext(text: string): GroundedContextInfo | null {
  const trimmed = text.trimStart();
  const patterns = [
    '[Background Context from Workspace Documents & Dynamic Memories]',
    '[Background Context from Workspace Memories & Vault Notes]',
    '[Background Context from Workspace Documents & Second Brain Memories]',
    '[Background Context',
    '[Hierarchical Cognitive Context',
    '[CONTEXT & MEMORY GROUNDING]',
  ];

  const matchedPattern = patterns.find((p) => trimmed.startsWith(p));
  if (!matchedPattern) {
    return null;
  }

  const afterHeader = trimmed.slice(matchedPattern.length);
  const doubleNewlineIdx = afterHeader.indexOf('\n\n');
  let context = '';
  let content = '';

  if (doubleNewlineIdx !== -1) {
    context = trimmed.slice(0, matchedPattern.length + doubleNewlineIdx).trim();
    content = afterHeader.slice(doubleNewlineIdx + 2).trim();
  } else {
    context = trimmed;
    content = '';
  }

  const hasDocuments =
    context.includes('Active Grounding Documents') ||
    context.includes('Active Document') ||
    context.includes('<active_grounding_context>') ||
    context.includes('Vault Note') ||
    context.includes('.md') ||
    context.includes('.pdf') ||
    context.includes('.docx');

  const hasMemories =
    context.includes('Dynamic Memories') ||
    context.includes('Second Brain Memories') ||
    context.includes('Memory (') ||
    context.includes('<memory_context>') ||
    context.includes('<second_brain_memory_context>') ||
    context.includes('Workspace Memories');

  return { context, content, hasDocuments, hasMemories };
}

export interface ThoughtProcessInfo {
  thoughts: string | null;
  content: string;
  isStreaming: boolean;
}

export function parseThoughts(text: string, isStreamingMessage: boolean): ThoughtProcessInfo {
  const match = text.match(/<thought>([\s\S]*?)(?:<\/thought>|$)/);
  if (!match) {
    return { thoughts: null, content: text, isStreaming: false };
  }
  const thoughts = (match[1] ?? '').trim();
  const hasClosing = text.includes('</thought>');
  const content = text.replace(/<thought>[\s\S]*?(?:<\/thought>|$)/, '').trim();
  return {
    thoughts: thoughts || null,
    content,
    isStreaming: isStreamingMessage && !hasClosing,
  };
}

export function ReActThoughtAccordion({
  thoughts,
  isStreaming = false,
}: {
  thoughts: string;
  isStreaming?: boolean;
}): JSX.Element {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <div className="mb-2.5 overflow-hidden rounded-lg border border-border bg-surface-100 text-xs">
      <button
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        aria-expanded={isOpen}
        aria-label="Toggle thinking process"
        className="flex w-full items-center justify-between px-3 py-2 text-left text-text-muted transition-colors hover:bg-surface-hover hover:text-text"
      >
        <span className="flex items-center gap-2">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              isStreaming ? 'bg-action animate-pulse motion-reduce:animate-none' : 'bg-text-dim'
            }`}
          />
          <span className="font-medium text-text">Thinking Process</span>
          {isStreaming && <span className="text-xs font-medium text-text-muted">Reasoning…</span>}
        </span>
        <span className="flex items-center gap-1.5 text-xs text-text-dim">
          <span>{isOpen ? 'Hide' : 'Show'}</span>
          <ChevronDownIcon
            size={14}
            className={`transition-transform duration-200 motion-reduce:transition-none ${
              isOpen ? 'rotate-180' : ''
            }`}
            aria-hidden="true"
          />
        </span>
      </button>
      {isOpen && (
        <div className="max-h-64 overflow-y-auto whitespace-pre-wrap border-t border-border-subtle bg-surface px-3.5 py-2.5 font-mono text-xs leading-relaxed text-text-muted">
          {thoughts}
        </div>
      )}
    </div>
  );
}

function AttachmentChip({ attachment }: { attachment: Attachment }) {
  return (
    <li className="rounded-full border border-border bg-surface-100 px-3 py-1 text-xs">
      <span className="font-mono text-text">{attachment.name}</span>
      {attachment.sizeBytes !== undefined && (
        <span className="text-text-dim"> · {fmtBytes(attachment.sizeBytes)}</span>
      )}
      {attachment.stored ? (
        <span className="text-success-fg"> · stored</span>
      ) : (
        <span className="text-error-fg"> · not stored</span>
      )}
      {attachment.stored && attachment.path && (
        <span className="font-mono text-text-dim"> {attachment.path}</span>
      )}
      {attachment.error && <span className="text-error-fg"> — {attachment.error}</span>}
    </li>
  );
}

function PhaseRow({ phase }: { phase: PhaseEvent }) {
  return (
    <li>
      <div className="flex items-center gap-2">
        {phase.ok === false && (
          <span className="text-error-fg">
            <XIcon size={12} aria-hidden="true" />
            <span className="sr-only">reported a problem</span>
          </span>
        )}
        <span className="text-text-dim capitalize">{phase.kind}</span>
        <span className="text-text">{phase.label}</span>
        <time dateTime={phase.at} className="ml-auto text-text-dim">
          {fmtTime(phase.at)}
        </time>
      </div>
      {phase.detail && <p className="text-text-muted mt-0.5">{phase.detail}</p>}
      {phase.issues && phase.issues.length > 0 && (
        <ul className="list-disc pl-4 mt-0.5 text-warning-fg">
          {phase.issues.map((issue, i) => (
            <li key={i}>{issue}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

function PlanBlock({ plan }: { plan: ExecutionPlan }) {
  const { planId, goalSummary, subtasks, sequential } = plan;
  const executionOrderLabel =
    subtasks.length <= 1 || sequential === undefined
      ? ''
      : sequential
        ? ' · sequential'
        : ' · parallel';
  return (
    <details className="mt-3 rounded-lg border border-border bg-surface-100 p-3 text-xs">
      <summary className="flex cursor-pointer select-none items-center justify-between gap-2 text-text-muted hover:text-text">
        <span className="font-medium text-text">
          Execution Plan ({subtasks.length} subtask{subtasks.length === 1 ? '' : 's'}
          {executionOrderLabel})
        </span>
      </summary>
      <div className="mt-2 space-y-1.5 border-l border-border-subtle pl-2.5 text-xs">
        {goalSummary && <div className="mb-1.5 text-text-muted">Goal: {goalSummary}</div>}
        {subtasks.map((st, i) => (
          <div key={st.taskId || `${st.title}-${i}`} className="flex flex-wrap items-center gap-2">
            <span className="text-text-dim tabular-nums">{i + 1}.</span>
            <span className="font-medium text-text">{st.title}</span>
            <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-xs text-text-secondary">
              @{st.agentAssigned}
            </span>
            {st.dependencies && st.dependencies.length > 0 && (
              <span className="text-text-dim">wait: {st.dependencies.join(', ')}</span>
            )}
          </div>
        ))}
        {planId && <div className="pt-1 font-mono text-xs text-text-dim">Plan ID: {planId}</div>}
      </div>
    </details>
  );
}

function ChatMessageItemComponent({
  message,
  agentColor,
  onCopy,
  onRetry,
  onEdit,
  onDelete,
  onDecide,
  onSend,
  onPinToMemory,
}: ChatMessageItemProps): JSX.Element {
  const { mode } = useAppMode();
  const isDevMode = mode === 'developer';
  const [copied, setCopied] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(message.text);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  /** Index of the proposal awaiting its second click. Approving runs a
   *  destructive action server-side, so one stray click must not fire it. */
  const [confirmingApprove, setConfirmingApprove] = useState<number | null>(null);
  const [isDossierOpen, setIsDossierOpen] = useState(false);
  const [showDetails, setShowDetails] = useState(false);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (copyTimer.current) clearTimeout(copyTimer.current);
    },
    [],
  );

  const handleCopy = useCallback(() => {
    onCopy(message.id);
    setCopied(true);
    if (copyTimer.current) clearTimeout(copyTimer.current);
    copyTimer.current = setTimeout(() => setCopied(false), COPY_FEEDBACK_MS);
  }, [message.id, onCopy]);

  const startEdit = useCallback(() => {
    setDraft(message.text);
    setEditing(true);
  }, [message.text]);

  const cancelEdit = useCallback(() => {
    setEditing(false);
    setDraft(message.text);
  }, [message.text]);

  const saveEdit = useCallback(() => {
    const next = draft.trim();
    if (!next) return;
    onEdit(message.id, next);
    setEditing(false);
  }, [draft, message.id, onEdit]);

  const isUser = message.role === 'user';
  const isError = message.status === 'error';
  const confidence = message.confidence;
  const isStreaming = message.status === 'streaming';
  const groundedContext = !isUser ? parseGroundedContext(message.text) : null;
  const thoughtInfo = !isUser
    ? parseThoughts(groundedContext ? groundedContext.content : message.text, isStreaming)
    : null;
  const isGroundedInDocument =
    (message.citations && message.citations.length > 0) ||
    Boolean(message.metadata?.['grounded_in_documents']) ||
    Boolean(message.metadata?.['grounded_in_document']) ||
    (groundedContext?.hasDocuments ?? false) ||
    message.text.includes('Active Grounding Documents');
  const isGroundedInMemory =
    message.text.includes('[Background Context from Workspace Memories') ||
    Boolean(message.metadata?.['grounded_in_memory']) ||
    (groundedContext?.hasMemories ?? false);
  const hasPhases = Boolean(!isUser && message.phases && message.phases.length > 0);
  const hasPlan = Boolean(!isUser && message.plan && message.plan.subtasks.length > 0);
  const hasTelemetryDetails = Boolean(
    confidence !== undefined ||
    message.highway ||
    message.s1LatencyMs !== undefined ||
    message.s2LatencyMs !== undefined ||
    message.model ||
    (message.squad && message.squad.length > 0) ||
    message.tokenUsage ||
    message.latencyMs !== undefined ||
    (!isDevMode && (hasPhases || hasPlan)),
  );

  return (
    <article className={`flex gap-3 ${isUser ? 'justify-end' : ''}`}>
      {!isUser && (
        <div
          aria-hidden="true"
          className="relative w-7 h-7 rounded-lg bg-surface-200 border border-border text-text-secondary flex items-center justify-center shrink-0 mt-0.5"
        >
          <CpuIcon size={14} />
          <span
            className={`absolute -bottom-0.5 -right-0.5 w-2 h-2 rounded-full ring-2 ring-surface ${agentColor}`}
          />
        </div>
      )}
      <div
        className={
          isUser
            ? 'max-w-[75%] bg-surface-elevated text-text border border-border-subtle rounded-xl px-4 py-3 shadow-card'
            : 'flex-1 min-w-0'
        }
      >
        {isUser ? (
          <div className="mb-1.5 flex items-center justify-end gap-2">
            {message.edited && (
              <span className="text-xs text-text-dim" title="This message was edited">
                edited
              </span>
            )}
            <time dateTime={message.timestamp} className="text-xs text-text-dim tabular-nums">
              {fmtTime(message.timestamp)}
            </time>
          </div>
        ) : (
          <div className="mb-2 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium capitalize text-text">
                {agentLabel(message.agentName)}
              </span>
              <time dateTime={message.timestamp} className="text-xs text-text-dim tabular-nums">
                {fmtTime(message.timestamp)}
              </time>
              {isGroundedInDocument && (
                <span
                  className="inline-flex items-center gap-1 rounded border border-info/25 bg-info/10 px-1.5 py-0.5 text-xs text-info-fg"
                  title="Grounded on active workspace documents"
                >
                  <FileTextIcon size={11} aria-hidden="true" />
                  Document
                </span>
              )}
              {isGroundedInMemory && (
                <span
                  className="inline-flex items-center gap-1 rounded border border-border bg-surface-200 px-1.5 py-0.5 text-xs text-text-secondary"
                  title="Grounded on saved workspace memories"
                >
                  <BrainIcon size={11} aria-hidden="true" />
                  Memory
                </span>
              )}
              {message.isPinnedToMemory && (
                <span
                  className="inline-flex items-center gap-1 rounded border border-success/25 bg-success/10 px-1.5 py-0.5 text-xs text-success-fg"
                  title="Saved to Memory Vault"
                >
                  <DatabaseIcon size={11} aria-hidden="true" />
                  Saved
                </span>
              )}
              {(message.groundingDossier || isGroundedInDocument || isGroundedInMemory) && (
                <button
                  type="button"
                  onClick={() => setIsDossierOpen(true)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded border border-border bg-surface-100 px-2 py-0.5 text-xs text-text-secondary transition-colors hover:bg-surface-hover hover:text-text"
                  title="Inspect sources checked for this reply"
                  aria-label="Inspect sources checked for this reply"
                >
                  <SearchIcon size={11} aria-hidden="true" />
                  Sources
                </button>
              )}
              {message.fallbackNotice && (
                <span
                  className="inline-flex items-center gap-1 rounded border border-warning/25 bg-warning/10 px-1.5 py-0.5 text-xs text-warning-fg"
                  title={
                    typeof message.fallbackNotice === 'string'
                      ? message.fallbackNotice
                      : `Fell back from ${message.fallbackNotice.requestedModel ?? 'requested'} to ${message.fallbackNotice.activeModel ?? 'active'}: ${message.fallbackNotice.reason ?? ''}`
                  }
                >
                  <AlertTriangleIcon size={11} aria-hidden="true" />
                  Fallback:{' '}
                  {typeof message.fallbackNotice === 'string'
                    ? message.fallbackNotice
                    : (message.fallbackNotice.activeModel ?? 'model')}
                </span>
              )}
              {hasTelemetryDetails && (
                <button
                  type="button"
                  onClick={() => setShowDetails((v) => !v)}
                  aria-expanded={showDetails}
                  className="ml-auto inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-text-dim transition-colors hover:bg-surface-hover hover:text-text"
                >
                  <span>Details</span>
                  <ChevronDownIcon
                    size={12}
                    className={`transition-transform duration-150 motion-reduce:transition-none ${
                      showDetails ? 'rotate-180' : ''
                    }`}
                    aria-hidden="true"
                  />
                </button>
              )}
            </div>
            {hasTelemetryDetails && showDetails && (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border-subtle bg-surface-100 px-2.5 py-1.5 text-xs text-text-secondary">
                {confidence !== undefined && (
                  <span
                    className={`inline-flex items-center rounded border px-1.5 py-0.5 tabular-nums ${
                      confidence >= 0.9
                        ? 'border-success/25 text-success-fg'
                        : confidence >= 0.6
                          ? 'border-warning/25 text-warning-fg'
                          : 'border-error/25 text-error-fg'
                    }`}
                    title="Intent confidence reported by the router"
                  >
                    {Math.round(confidence * 100)}%
                  </span>
                )}
                {message.highway && (
                  <span
                    className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5"
                    title={`Routing mode: ${message.highway}`}
                  >
                    {message.highway === 'A' || message.highway.includes('highway_a')
                      ? 'Fast route'
                      : message.highway.includes('fused')
                        ? 'Blended route'
                        : 'Standard route'}
                  </span>
                )}
                {message.s1LatencyMs !== undefined && (
                  <span
                    className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5 tabular-nums"
                    title="Router latency"
                  >
                    <ZapIcon size={11} aria-hidden="true" />
                    Router {message.s1LatencyMs}ms
                  </span>
                )}
                {message.s2LatencyMs !== undefined && (
                  <span
                    className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5 tabular-nums"
                    title="Model generation latency"
                  >
                    <CpuIcon size={11} aria-hidden="true" />
                    Model {message.s2LatencyMs}ms
                  </span>
                )}
                {message.model && (
                  <span
                    className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5 font-mono"
                    title={`Model: ${message.model}`}
                  >
                    <ZapIcon size={11} aria-hidden="true" />
                    {message.model}
                  </span>
                )}
                {message.squad && message.squad.length > 0 && (
                  <span
                    className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5"
                    title={`Specialist squad: ${message.squad.join(', ')}`}
                  >
                    <UsersIcon size={11} aria-hidden="true" />
                    Squad ({message.squad.length})
                  </span>
                )}
                {message.tokenUsage && (
                  <span
                    className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5 tabular-nums"
                    title={`Tokens: ${message.tokenUsage.promptTokens} in / ${message.tokenUsage.completionTokens} out (${message.tokenUsage.totalTokens} total)`}
                  >
                    {message.tokenUsage.totalTokens} tok
                  </span>
                )}
                {message.latencyMs !== undefined && (
                  <span className="ml-auto tabular-nums text-text-dim" title="Round trip time">
                    {message.latencyMs}ms
                  </span>
                )}
                {!isDevMode && hasPhases && message.phases && (
                  <details className="w-full rounded-lg border border-border-subtle bg-surface p-2.5 text-xs">
                    <summary className="cursor-pointer select-none text-text-muted hover:text-text">
                      Reasoning trace ({message.phases.length} step
                      {message.phases.length === 1 ? '' : 's'})
                    </summary>
                    <ol className="mt-2 space-y-1.5 border-l border-border-subtle pl-2.5">
                      {message.phases.map((p, i) => (
                        <PhaseRow key={`${p.kind}-${p.at}-${i}`} phase={p} />
                      ))}
                    </ol>
                  </details>
                )}
                {!isDevMode && hasPlan && message.plan && (
                  <div className="w-full">
                    <PlanBlock plan={message.plan} />
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {editing ? (
          <div className="space-y-2">
            <label htmlFor={`edit-${message.id}`} className="sr-only">
              Edit your message
            </label>
            <textarea
              id={`edit-${message.id}`}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              rows={3}
              className="w-full resize-y rounded-lg border border-border bg-surface-100 px-3 py-2 text-sm text-text focus:outline-hidden focus:ring-2 focus:ring-accent/20 focus:border-accent"
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={saveEdit}
                disabled={!draft.trim()}
                className="rounded-full bg-action px-3 py-1 text-xs font-medium text-action-fg hover:bg-action-hover disabled:cursor-not-allowed disabled:opacity-40"
              >
                Save
              </button>
              <button
                type="button"
                onClick={cancelEdit}
                className="rounded-full border border-border px-3 py-1 text-xs text-text-muted hover:bg-surface-hover hover:text-text"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : isUser ? (
          <div className="text-sm leading-relaxed whitespace-pre-wrap break-words text-text">
            {message.text}
          </div>
        ) : (
          <div className="relative">
            {thoughtInfo?.thoughts && (
              <ReActThoughtAccordion
                thoughts={thoughtInfo.thoughts}
                isStreaming={thoughtInfo.isStreaming}
              />
            )}
            {message.parallelOutputs && Object.keys(message.parallelOutputs).length > 0 ? (
              <ParallelAgentStreamCard
                parallelOutputs={message.parallelOutputs}
                synthesisText={thoughtInfo?.content || message.text}
                isStreaming={message.status === 'streaming'}
                onSelectAgent={(agent) => onSend(`@${agent} `)}
              />
            ) : groundedContext ? (
              <>
                <details className="mb-2 rounded-lg border border-border bg-surface-100 p-2.5 text-xs text-text-muted">
                  <summary className="flex cursor-pointer select-none items-center justify-between gap-2 font-medium hover:text-text">
                    <span className="flex items-center gap-1.5">
                      {isGroundedInDocument && (
                        <span className="inline-flex items-center gap-1 font-medium text-info-fg">
                          <FileTextIcon size={12} aria-hidden="true" />
                          Active documents
                        </span>
                      )}
                      {isGroundedInDocument && isGroundedInMemory && (
                        <span className="text-text-dim">+</span>
                      )}
                      {isGroundedInMemory && (
                        <span className="inline-flex items-center gap-1 font-medium text-text-secondary">
                          <BrainIcon size={12} aria-hidden="true" />
                          Saved notes
                        </span>
                      )}
                      {!isGroundedInDocument && !isGroundedInMemory && (
                        <span className="inline-flex items-center gap-1">
                          <BrainIcon size={12} aria-hidden="true" />
                          Context used
                        </span>
                      )}
                    </span>
                    <span className="text-xs text-text-dim">Context</span>
                  </summary>
                  <pre className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap font-mono text-xs leading-relaxed text-text-muted">
                    {groundedContext.context}
                  </pre>
                </details>
                {thoughtInfo?.content ? <ChatMarkdown>{thoughtInfo.content}</ChatMarkdown> : null}
              </>
            ) : thoughtInfo?.content ? (
              <ChatMarkdown>{thoughtInfo.content}</ChatMarkdown>
            ) : null}
            {message.status === 'streaming' && (
              <>
                {/* A bare styled span announces nothing. The caret carries the
                    state visually and the sr-only sibling carries it in words. */}
                <span
                  aria-hidden="true"
                  className="inline-block w-2 h-4 ml-1 bg-text-dim align-middle animate-pulse motion-reduce:animate-none"
                />
                <span className="sr-only">Assistant is responding</span>
              </>
            )}
          </div>
        )}

        {isUser && message.attachments && message.attachments.length > 0 && (
          <div className="mt-3">
            <ul className="flex flex-wrap gap-1.5">
              {message.attachments.map((a) => (
                <AttachmentChip key={a.id} attachment={a} />
              ))}
            </ul>
            <p className="mt-1.5 text-xs text-text-dim">
              The agent received the stored reference. File contents are not shown here.
            </p>
          </div>
        )}

        {isDevMode && !isUser && message.phases && message.phases.length > 0 && (
          <details className="mt-3 rounded-lg border border-border bg-surface-100 p-3 text-xs">
            <summary className="cursor-pointer select-none text-text-muted hover:text-text">
              Reasoning trace ({message.phases.length} step
              {message.phases.length === 1 ? '' : 's'})
            </summary>
            <ol className="mt-2 space-y-1.5 border-l border-border-subtle pl-2.5">
              {message.phases.map((p, i) => (
                <PhaseRow key={`${p.kind}-${p.at}-${i}`} phase={p} />
              ))}
            </ol>
          </details>
        )}

        {!isUser && message.toolCalls && message.toolCalls.length > 0 && (
          <div
            aria-label="Tool execution ladder"
            className="mt-3 rounded-lg border border-border bg-surface-100 p-2.5 text-xs"
          >
            <div className="mb-2 flex items-center justify-between text-xs font-medium text-text-dim">
              <span>Tool execution</span>
              <span className="tabular-nums">
                {message.toolCalls.length} step{message.toolCalls.length === 1 ? '' : 's'}
              </span>
            </div>
            <ul className="space-y-1.5 border-l border-border pl-3">
              {message.toolCalls.map((t, i) => (
                <li key={`${t.name}-${i}`} className="flex items-center gap-2 text-xs">
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                      t.status === 'done'
                        ? 'bg-success'
                        : t.status === 'error'
                          ? 'bg-error'
                          : 'bg-warning'
                    }`}
                  />
                  <span className="font-mono font-medium text-text">{t.name}</span>
                  <span className="ml-auto text-xs tabular-nums text-text-dim">
                    {/* No duration reported means no duration shown. The old
                        renderer printed a hardcoded 240ms/350ms here, which reads
                        as a measurement and is not one. */}
                    {t.status}
                    {t.latencyMs !== undefined ? ` · ${t.latencyMs}ms` : ''}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {isDevMode && !isUser && message.plan && message.plan.subtasks.length > 0 && (
          <PlanBlock plan={message.plan} />
        )}

        {!isUser && message.citations && message.citations.length > 0 && (
          <ul className="mt-3 flex gap-2 overflow-x-auto">
            {message.citations.map((c, i) => {
              const meta = [c.pageOrSection, c.excerpt].filter(Boolean).join(' — ');
              const inner = (
                <>
                  <span>{c.title}</span>
                  {meta && <span className="text-text-dim"> · {meta}</span>}
                </>
              );
              return (
                <li key={`${c.title}-${i}`} className="shrink-0">
                  {c.uri ? (
                    <a
                      href={c.uri}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-block text-xs border border-border/50 rounded-full px-3 py-1 hover:bg-surface-hover"
                    >
                      {inner}
                    </a>
                  ) : (
                    /* No uri: render plain text. `href="#"` produced a link that
                        looks actionable, jumps to the top of the page, and goes
                        nowhere. */
                    <span className="inline-block text-xs border border-border/50 rounded-full px-3 py-1 text-text-muted">
                      {inner}
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {!isUser && message.proposals && message.proposals.length > 0 && (
          <div className="mt-3 space-y-2">
            {message.proposals.map((p, i) => {
              const resolved = isProposalResolved(p.status);
              return (
                <div
                  key={p.title + i}
                  className="rounded-xl border border-warning/20 bg-warning/10 p-3"
                >
                  <p className="text-sm font-medium text-text">{p.title}</p>
                  {p.detail && <p className="text-xs text-text-muted mt-1">{p.detail}</p>}
                  {p.status === 'error' && (
                    <p className="text-xs text-error-fg mt-1.5">
                      {message.error?.message ||
                        'Action failed. Pending approvals live in Notifications.'}
                    </p>
                  )}
                  {p.status === 'expired' && (
                    <p className="text-xs text-text-dim mt-1.5">Expired</p>
                  )}
                  <div className="mt-2 flex gap-2">
                    {p.status === 'approved' ? (
                      <span className="flex-1 text-center rounded-lg text-xs py-1.5 bg-success/15 text-success-fg border border-success/30">
                        Approved
                      </span>
                    ) : (
                      <button
                        type="button"
                        disabled={resolved}
                        onClick={() => {
                          if (confirmingApprove === i) {
                            onDecide(message.id, i, 'approve');
                            setConfirmingApprove(null);
                          } else {
                            setConfirmingApprove(i);
                          }
                        }}
                        className={`flex-1 rounded-lg text-xs py-1.5 disabled:opacity-40 disabled:cursor-default ${
                          confirmingApprove === i
                            ? 'bg-error text-error-on-solid font-semibold'
                            : 'bg-action text-action-fg hover:bg-action-hover'
                        }`}
                      >
                        {confirmingApprove === i ? 'Confirm approve' : 'Approve'}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={resolved}
                      onClick={() => onDecide(message.id, i, 'reject')}
                      className={`flex-1 rounded-lg text-xs py-1.5 disabled:opacity-40 disabled:cursor-default ${
                        p.status === 'rejected'
                          ? 'bg-error/15 text-error-fg border border-error/30'
                          : 'border border-border-strong text-text hover:bg-surface-hover'
                      }`}
                    >
                      {p.status === 'rejected' ? 'Rejected' : 'Reject'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {!isUser && message.questions && message.questions.length > 0 && (
          <ul className="mt-3 flex flex-wrap gap-1.5">
            {message.questions.map((q, i) => (
              <li key={q + i} className="max-w-full">
                <button
                  type="button"
                  onClick={() => onSend(q)}
                  className="rounded-lg border border-border bg-surface-100 px-3 py-1.5 text-left text-xs text-text hover:bg-surface-hover hover:border-border-strong transition-colors"
                >
                  {q}
                </button>
              </li>
            ))}
          </ul>
        )}

        {!isUser && message.actionChips && message.actionChips.length > 0 && (
          <ul className="mt-3 flex flex-wrap gap-2 pt-2 border-t border-border-subtle">
            {message.actionChips.map((chip, i) => (
              <li key={chip + i}>
                <button
                  type="button"
                  onClick={() => onSend(chip)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg bg-surface-elevated hover:bg-surface-hover text-text border border-border-strong transition-colors cursor-pointer"
                >
                  {chip}
                </button>
              </li>
            ))}
          </ul>
        )}

        {message.status === 'stopped' && <p className="mt-2 text-xs text-text-dim">Stopped.</p>}

        {message.status === 'background' && (
          <p className="mt-2 text-xs text-warning-fg">
            Still running on the server. This client stopped waiting for updates, so newer output is
            not shown here.
          </p>
        )}

        {isError &&
          (message.error?.code ||
            !thoughtInfo?.content?.trim() ||
            thoughtInfo.content.trim() !== (message.error?.message || '').trim()) && (
            <p className="mt-2 break-words text-xs text-error-fg">
              {message.error?.message || 'This message failed without a reason.'}
              {message.error?.code ? ` (${message.error.code})` : ''}
            </p>
          )}

        {!(isStreaming && !message.text) && (
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex min-h-[36px] sm:min-h-[28px] items-center gap-1 rounded px-1.5 py-0.5 text-text-dim transition-colors hover:bg-surface-hover hover:text-text"
            >
              {copied ? (
                <>
                  <CheckIcon size={12} className="text-success-fg" aria-hidden="true" />
                  <span role="status">Copied</span>
                </>
              ) : (
                'Copy'
              )}
            </button>

            {!isUser && !isError && (
              <button
                type="button"
                onClick={() => onRetry(message.id)}
                className="inline-flex min-h-[36px] sm:min-h-[28px] items-center rounded px-1.5 py-0.5 text-text-dim transition-colors hover:bg-surface-hover hover:text-text"
              >
                Regenerate
              </button>
            )}

            {!isUser && onPinToMemory && (
              <button
                type="button"
                onClick={() => onPinToMemory(message.id)}
                disabled={message.isPinnedToMemory}
                className={`inline-flex min-h-[36px] sm:min-h-[28px] items-center gap-1 rounded px-1.5 py-0.5 text-xs transition-colors ${
                  message.isPinnedToMemory
                    ? 'cursor-default text-success-fg'
                    : 'text-text-dim hover:bg-surface-hover hover:text-text'
                }`}
                title={message.isPinnedToMemory ? 'Saved to Memory Vault' : 'Save to Memory Vault'}
              >
                <DatabaseIcon size={12} aria-hidden="true" />
                <span>{message.isPinnedToMemory ? 'Saved to Vault' : 'Save to Vault'}</span>
              </button>
            )}

            {isError && (
              <button
                type="button"
                onClick={() => onRetry(message.id)}
                className="inline-flex min-h-[36px] sm:min-h-[28px] items-center rounded px-1.5 py-0.5 text-text hover:underline"
              >
                Retry
              </button>
            )}

            {isUser && !editing && (
              <button
                type="button"
                onClick={startEdit}
                className="inline-flex min-h-[36px] sm:min-h-[28px] items-center rounded px-1.5 py-0.5 text-text-dim transition-colors hover:bg-surface-hover hover:text-text"
              >
                Edit
              </button>
            )}

            {confirmingDelete ? (
              <span className="inline-flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    onDelete(message.id);
                    setConfirmingDelete(false);
                  }}
                  className="min-h-[36px] sm:min-h-[28px] rounded-md bg-error px-2 py-0.5 font-medium text-error-on-solid hover:opacity-90"
                >
                  Confirm delete
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingDelete(false)}
                  className="min-h-[36px] sm:min-h-[28px] rounded px-1.5 py-0.5 text-text-dim hover:bg-surface-hover hover:text-text"
                >
                  Cancel
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmingDelete(true)}
                className="inline-flex min-h-[36px] sm:min-h-[28px] items-center rounded px-1.5 py-0.5 text-text-dim transition-colors hover:bg-surface-hover hover:text-error-fg"
              >
                Delete
              </button>
            )}
          </div>
        )}
      </div>

      <GroundingDossierModal
        isOpen={isDossierOpen}
        onClose={() => setIsDossierOpen(false)}
        dossier={message.groundingDossier}
        agentName={message.agentName}
      />
    </article>
  );
}

/**
 * The transcript render boundary.
 *
 * A restored thread holds up to `MAX_MESSAGES_PER_THREAD` (200) messages, and each
 * agent message mounts a full react-markdown tree. Without this boundary a single
 * streamed token re-rendered the whole transcript, so every message re-parsed its
 * markdown on every frame of the response — the dominant cost while an agent is
 * answering, and the reason the store coalesces renders at 40ms as a workaround
 * rather than a fix.
 *
 * Memo compares props shallowly, so it only pays off while every prop is
 * referentially stable: `chat-store` already replaces only the message being
 * patched, and `ChatWindow` memoises the callbacks it passes. An inline arrow in
 * either place silently disables this.
 */
export const ChatMessageItem = memo(ChatMessageItemComponent);
