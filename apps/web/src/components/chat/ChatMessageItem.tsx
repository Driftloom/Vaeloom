'use client';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { JSX } from 'react';
import {
  AlertTriangleIcon,
  BrainIcon,
  CheckIcon,
  CpuIcon,
  DatabaseIcon,
  FileTextIcon,
  SearchIcon,
  UsersIcon,
  XIcon,
  ZapIcon,
} from '@vaeloom/ui-kit';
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
    <div className="mb-2.5 rounded-lg border border-border/60 bg-surface-50/70 overflow-hidden text-xs">
      <button
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        aria-expanded={isOpen}
        aria-label="Toggle thinking process"
        className="w-full flex items-center justify-between px-3 py-2 text-text-muted hover:text-text hover:bg-surface-100/50 transition-colors text-left font-mono"
      >
        <span className="flex items-center gap-2">
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              isStreaming ? 'bg-action animate-pulse motion-reduce:animate-none' : 'bg-text-dim'
            }`}
          />
          <span className="font-medium text-text">Thinking Process</span>
          {isStreaming && (
            <span className="text-[11px] text-text-muted font-medium">Reasoning…</span>
          )}
        </span>
        <span className="flex items-center gap-1.5 text-text-dim text-[11px]">
          <span>{isOpen ? 'Hide' : 'Show'}</span>
          <svg
            className={`w-3.5 h-3.5 transition-transform duration-200 ${isOpen ? 'rotate-180' : ''}`}
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
          >
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
          </svg>
        </span>
      </button>
      {isOpen && (
        <div className="px-3.5 py-2.5 border-t border-border/40 bg-surface-100/40 text-text-muted leading-relaxed font-mono text-[11px] whitespace-pre-wrap max-h-64 overflow-y-auto">
          {thoughts}
        </div>
      )}
    </div>
  );
}

function AttachmentChip({ attachment }: { attachment: Attachment }) {
  return (
    <li className="text-2xs border border-border/50 rounded-full px-3 py-1 bg-surface-50">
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
        <span className="text-text-dim font-mono"> {attachment.path}</span>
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
  return (
    <details className="mt-3 text-xs bg-surface/50 border border-border/50 rounded-lg p-3">
      <summary className="font-mono text-text-muted cursor-pointer hover:text-text select-none flex items-center justify-between gap-2">
        <span className="font-medium text-text">
          Execution Plan ({subtasks.length} subtask{subtasks.length === 1 ? '' : 's'}
          {/* `sequential` is optional. Absent means the backend did not say, so
              the label stays silent rather than asserting "parallel". */}
          {sequential === undefined ? '' : sequential ? ' · sequential' : ' · parallel'})
        </span>
        <span className="text-2xs text-text-dim font-mono">{planId || 'DAG'}</span>
      </summary>
      <div className="mt-2 space-y-1.5 pl-2 border-l border-border/40 font-mono text-2xs">
        {goalSummary && <div className="text-text-dim italic mb-1.5">Goal: {goalSummary}</div>}
        {subtasks.map((st, i) => (
          <div key={st.taskId || `${st.title}-${i}`} className="flex items-center gap-2 flex-wrap">
            <span className="text-text-dim">{i + 1}.</span>
            <span className="font-medium text-text">{st.title}</span>
            <span className="text-primary text-2xs px-1.5 py-0.5 rounded bg-surface border border-border/50">
              @{st.agentAssigned}
            </span>
            {st.dependencies && st.dependencies.length > 0 && (
              <span className="text-text-dim">wait: {st.dependencies.join(', ')}</span>
            )}
          </div>
        ))}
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
  const [copied, setCopied] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(message.text);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  /** Index of the proposal awaiting its second click. Approving runs a
   *  destructive action server-side, so one stray click must not fire it. */
  const [confirmingApprove, setConfirmingApprove] = useState<number | null>(null);
  const [isDossierOpen, setIsDossierOpen] = useState(false);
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
          <div className="flex items-center justify-end gap-2 mb-1.5">
            {message.edited && (
              <span className="text-2xs text-text-dim" title="This message was edited">
                edited
              </span>
            )}
            <time dateTime={message.timestamp} className="text-2xs text-text-dim">
              {fmtTime(message.timestamp)}
            </time>
          </div>
        ) : (
          <div className="flex items-center gap-2 mb-1.5 flex-wrap">
            <span className="text-xs font-medium text-text capitalize">
              {agentLabel(message.agentName)}
            </span>
            <time dateTime={message.timestamp} className="text-2xs text-text-dim">
              {fmtTime(message.timestamp)}
            </time>
            {confidence !== undefined && (
              <span
                className={`text-2xs font-mono px-1.5 py-0.5 rounded border tabular-nums ${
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
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border"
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
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border tabular-nums"
                title="Router latency"
              >
                <ZapIcon size={10} aria-hidden="true" />
                Router {message.s1LatencyMs}ms
              </span>
            )}
            {message.s2LatencyMs !== undefined && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border tabular-nums"
                title="Model generation latency"
              >
                <CpuIcon size={10} aria-hidden="true" />
                Model {message.s2LatencyMs}ms
              </span>
            )}
            {isGroundedInDocument && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-info/10 text-info-fg border border-info/25"
                title="Grounded on active workspace documents"
              >
                <FileTextIcon size={10} aria-hidden="true" />
                Document
              </span>
            )}
            {isGroundedInMemory && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border"
                title="Grounded on saved workspace memories"
              >
                <BrainIcon size={10} aria-hidden="true" />
                Memory
              </span>
            )}
            {message.model && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border"
                title={`Model: ${message.model}`}
              >
                <ZapIcon size={10} aria-hidden="true" />
                {message.model}
              </span>
            )}
            {message.squad && message.squad.length > 0 && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border"
                title={`Specialist squad: ${message.squad.join(', ')}`}
              >
                <UsersIcon size={10} aria-hidden="true" />
                Squad ({message.squad.length})
              </span>
            )}
            {message.isPinnedToMemory && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-success/10 text-success-fg border border-success/25"
                title="Saved to Memory Vault"
              >
                <DatabaseIcon size={10} aria-hidden="true" />
                Saved
              </span>
            )}
            {message.tokenUsage && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-text-secondary border border-border tabular-nums"
                title={`Tokens: ${message.tokenUsage.promptTokens} in / ${message.tokenUsage.completionTokens} out (${message.tokenUsage.totalTokens} total)`}
              >
                {message.tokenUsage.totalTokens} tok
              </span>
            )}
            {(message.groundingDossier || isGroundedInDocument || isGroundedInMemory) && (
              <button
                type="button"
                onClick={() => setIsDossierOpen(true)}
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-surface-200 text-success-fg border border-border hover:bg-surface-hover transition-colors cursor-pointer"
                title="Inspect sources checked for this reply"
                aria-label="Inspect sources checked for this reply"
              >
                <SearchIcon size={10} aria-hidden="true" />
                Sources
              </button>
            )}
            {message.fallbackNotice && (
              <span
                className="inline-flex items-center gap-1 text-2xs font-mono px-1.5 py-0.5 rounded bg-warning/10 text-warning-fg border border-warning/25"
                title={
                  typeof message.fallbackNotice === 'string'
                    ? message.fallbackNotice
                    : `Fell back from ${message.fallbackNotice.requestedModel ?? 'requested'} to ${message.fallbackNotice.activeModel ?? 'active'}: ${message.fallbackNotice.reason ?? ''}`
                }
              >
                <AlertTriangleIcon size={10} aria-hidden="true" />
                Fallback:{' '}
                {typeof message.fallbackNotice === 'string'
                  ? message.fallbackNotice
                  : (message.fallbackNotice.activeModel ?? 'model')}
              </span>
            )}
            {message.latencyMs !== undefined && (
              <span className="ml-auto text-2xs font-mono text-text-dim" title="Round trip time">
                {message.latencyMs}ms
              </span>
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
                className="rounded-full bg-action text-action-fg px-3 py-1 text-2xs font-medium hover:bg-action-hover disabled:opacity-40 disabled:cursor-not-allowed"
              >
                Save
              </button>
              <button
                type="button"
                onClick={cancelEdit}
                className="rounded-full border border-border px-3 py-1 text-2xs text-text-muted hover:bg-surface-hover hover:text-text"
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
                <details className="mb-2 text-xs bg-surface-50 border border-border rounded-lg p-2.5 text-text-muted">
                  <summary className="cursor-pointer font-medium select-none hover:text-text flex items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5">
                      {isGroundedInDocument && (
                        <span className="inline-flex items-center gap-1 text-info-fg font-medium">
                          <FileTextIcon size={12} aria-hidden="true" />
                          Active documents
                        </span>
                      )}
                      {isGroundedInDocument && isGroundedInMemory && (
                        <span className="text-text-dim">+</span>
                      )}
                      {isGroundedInMemory && (
                        <span className="inline-flex items-center gap-1 text-text-secondary font-medium">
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
                    <span className="text-2xs text-text-dim font-mono">Context</span>
                  </summary>
                  <pre className="mt-2 whitespace-pre-wrap font-mono text-2xs text-text-muted leading-relaxed max-h-60 overflow-y-auto">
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
            <p className="text-2xs text-text-dim mt-1.5">
              The agent received the stored reference. File contents are not shown here.
            </p>
          </div>
        )}

        {!isUser && message.phases && message.phases.length > 0 && (
          <details className="mt-3 rounded-lg border border-border/50 bg-surface/50 p-3 font-mono text-2xs">
            <summary className="cursor-pointer select-none text-text-muted hover:text-text">
              Reasoning trace ({message.phases.length} step
              {message.phases.length === 1 ? '' : 's'})
            </summary>
            <ol className="mt-2 space-y-1.5 pl-2 border-l border-border/40">
              {message.phases.map((p, i) => (
                <PhaseRow key={`${p.kind}-${p.at}-${i}`} phase={p} />
              ))}
            </ol>
          </details>
        )}

        {!isUser && message.toolCalls && message.toolCalls.length > 0 && (
          <div
            aria-label="Tool execution ladder"
            className="mt-3 rounded-lg border border-border/50 bg-surface-50/50 p-2.5 font-mono text-xs"
          >
            <div className="text-2xs text-text-dim mb-2 font-medium flex items-center justify-between">
              <span>Tool execution</span>
              <span>
                {message.toolCalls.length} step{message.toolCalls.length === 1 ? '' : 's'}
              </span>
            </div>
            <ul className="space-y-1.5 border-l border-border pl-3">
              {message.toolCalls.map((t, i) => (
                <li key={`${t.name}-${i}`} className="flex items-center gap-2 text-xs">
                  <span
                    className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                      t.status === 'done'
                        ? 'bg-success'
                        : t.status === 'error'
                          ? 'bg-error'
                          : 'bg-warning'
                    }`}
                  />
                  <span className="text-text font-medium">{t.name}</span>
                  <span className="text-text-dim ml-auto text-2xs">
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

        {!isUser && message.plan && message.plan.subtasks.length > 0 && (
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
                  className="rounded-lg border border-border bg-surface-50 px-3 py-1.5 text-left text-xs text-text hover:bg-surface-hover hover:border-border-strong transition-colors"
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

        {message.status === 'stopped' && <p className="text-2xs text-text-dim mt-2">Stopped.</p>}

        {message.status === 'background' && (
          <p className="text-2xs text-warning-fg mt-2">
            Still running on the server. This client stopped waiting for updates, so newer output is
            not shown here.
          </p>
        )}

        {isError &&
          (message.error?.code ||
            !thoughtInfo?.content?.trim() ||
            thoughtInfo.content.trim() !== (message.error?.message || '').trim()) && (
            <p className="text-xs text-error-fg mt-2 break-words">
              {message.error?.message || 'This message failed without a reason.'}
              {message.error?.code ? ` (${message.error.code})` : ''}
            </p>
          )}

        {!(isStreaming && !message.text) && (
          <div className="mt-2 flex items-center gap-3 text-2xs flex-wrap">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1 text-text-dim hover:text-text"
            >
              {copied ? (
                <>
                  <CheckIcon size={11} className="text-success-fg" aria-hidden="true" />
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
                className="text-text-dim hover:text-text"
              >
                Regenerate
              </button>
            )}

            {!isUser && onPinToMemory && (
              <button
                type="button"
                onClick={() => onPinToMemory(message.id)}
                disabled={message.isPinnedToMemory}
                className={`inline-flex items-center gap-1 text-2xs transition-colors ${
                  message.isPinnedToMemory
                    ? 'text-success-fg cursor-default'
                    : 'text-text-dim hover:text-text'
                }`}
                title={message.isPinnedToMemory ? 'Saved to Memory Vault' : 'Save to Memory Vault'}
              >
                <DatabaseIcon size={11} aria-hidden="true" />
                <span>{message.isPinnedToMemory ? 'Saved to Vault' : 'Save to Vault'}</span>
              </button>
            )}

            {isError && (
              <button
                type="button"
                onClick={() => onRetry(message.id)}
                className="text-text hover:underline"
              >
                Retry
              </button>
            )}

            {isUser && !editing && (
              <button type="button" onClick={startEdit} className="text-text-dim hover:text-text">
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
                  className="rounded-md bg-error text-error-on-solid px-2 py-0.5 font-medium hover:opacity-90"
                >
                  Confirm delete
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingDelete(false)}
                  className="text-text-dim hover:text-text"
                >
                  Cancel
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmingDelete(true)}
                className="text-text-dim hover:text-error-fg"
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
