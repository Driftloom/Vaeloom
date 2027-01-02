'use client';

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  ArrowUpIcon,
  CheckIcon,
  ChevronDownIcon,
  CpuIcon,
  PlusIcon,
  SparklesIcon,
  XIcon,
  ZapIcon,
} from '@vaeloom/ui-kit';
import type { CatalogAgent } from '@/lib/api-client';
import { ChatModelSelector } from './ChatModelSelector';
import { ChatSessionInspectorPopover } from './ChatSessionInspectorPopover';
import { ChatSquadPopover } from './ChatSquadPopover';
import { ChatStylePopover } from './ChatStylePopover';
import type {
  ChatSkill,
  MentionTarget,
  ModelOption,
  ProviderConnectionInfo,
  ReasoningEffort,
  SlashCommand,
} from './types';

/** Auto-grow ceiling so the composer can never push the transcript off-screen. */
const MAX_TEXTAREA_PX = 160;

export interface ChatComposerProps {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  onStop: () => void;
  busy: boolean;
  commands: SlashCommand[];
  commandsState: 'loading' | 'ready' | 'error';
  commandsError?: string;
  mentionTargets: MentionTarget[];
  selectedAgent: string;
  onSelectAgent: (name: string) => void;
  attachment: File | null;
  onAttachment: (file: File | null) => void;
  maxLength: number;
  persistenceError?: string | null;
  inputRef?: React.RefObject<HTMLTextAreaElement | null>;
  selectedSquad?: string[];
  onToggleSquadAgent?: (agentId: string) => void;
  onSelectSquad?: (squad: string[]) => void;
  defaultSquadOpen?: boolean;
  catalog?: CatalogAgent[];
  selectedModel?: string;
  selectedProvider?: string;
  onSelectModel?: (modelId: string, provider?: string) => void;
  availableModels?: ModelOption[];
  providers?: ProviderConnectionInfo[];
  modelsLoading?: boolean;
  modelsError?: string | null;
  modelsFetchedAt?: string | null;
  onRefreshModels?: () => void;
  defaultModelsOpen?: boolean;
  temperature?: number;
  onTemperatureChange?: (temp: number) => void;
  reasoningEffort?: ReasoningEffort;
  onReasoningEffortChange?: (effort: ReasoningEffort) => void;
  workspaceId?: string;
  durableMode?: boolean;
  onDurableModeChange?: (v: boolean) => void;
  durableUnavailable?: boolean;
  contextTotalTokens?: number;
  contextMaxTokens?: number;
  onCompact?: () => void;
  isCompacting?: boolean;
  onToggleMemoryDrawer?: () => void;
  enabledSkills?: ChatSkill[];
  activeSkill?: string | null;
  onActiveSkillChange?: (skill: string | null) => void;
}

type PopupKind = 'slash' | 'mention';

interface PopupState {
  kind: PopupKind;
  query: string;
  start: number;
  activeIndex: number;
}

interface TriggerMatch {
  kind: PopupKind;
  query: string;
  start: number;
}

function detectTrigger(v: string): TriggerMatch | null {
  let tokenStart = 0;
  for (let i = v.length - 1; i >= 0; i--) {
    const ch = v[i];
    if (ch === ' ' || ch === '\n' || ch === '\t' || ch === '\r') {
      tokenStart = i + 1;
      break;
    }
  }
  const token = v.slice(tokenStart);
  const first = token.charAt(0);
  if (first !== '/' && first !== '@') return null;
  return { kind: first === '/' ? 'slash' : 'mention', query: token.slice(1), start: tokenStart };
}

function monogram(raw: string): string {
  return raw
    .replace(/[^a-z0-9]/gi, '')
    .slice(0, 2)
    .toUpperCase();
}

export function ChatComposer(props: ChatComposerProps): React.JSX.Element {
  const {
    value,
    onChange,
    onSubmit,
    onStop,
    busy,
    commands,
    commandsState,
    commandsError,
    mentionTargets,
    selectedAgent,
    onSelectAgent,
    attachment,
    onAttachment,
    maxLength,
    persistenceError,
    inputRef,
    selectedSquad = [],
    onToggleSquadAgent,
    onSelectSquad,
    defaultSquadOpen = false,
    catalog,
    selectedModel,
    selectedProvider,
    onSelectModel,
    availableModels,
    providers,
    modelsLoading = false,
    modelsError = null,
    modelsFetchedAt = null,
    onRefreshModels,
    defaultModelsOpen = false,
    temperature = 0.7,
    onTemperatureChange,
    reasoningEffort = 'auto',
    onReasoningEffortChange,
    workspaceId,
    durableMode = false,
    onDurableModeChange,
    durableUnavailable = false,
    contextTotalTokens = 0,
    contextMaxTokens,
    onCompact,
    isCompacting,
    onToggleMemoryDrawer,
    enabledSkills = [],
    activeSkill: controlledActiveSkill,
    onActiveSkillChange,
  } = props;

  const [internalActiveSkill, setInternalActiveSkill] = useState<string | null>(null);
  const activeSkill =
    controlledActiveSkill !== undefined ? controlledActiveSkill : internalActiveSkill;
  const setActiveSkill = useCallback(
    (skill: string | null) => {
      setInternalActiveSkill(skill);
      onActiveSkillChange?.(skill);
    },
    [onActiveSkillChange],
  );

  useEffect(() => {
    const skillMatch = value.match(/^\/skill:([a-zA-Z0-9_-]+)/);
    const mentionMatch = value.match(/^@([a-zA-Z0-9_-]+):/);
    const detected =
      skillMatch?.[1] ||
      (mentionMatch &&
      enabledSkills.some((s) => s.slug === mentionMatch[1] || s.name === mentionMatch[1])
        ? mentionMatch[1]
        : null);
    if (detected && detected !== activeSkill) {
      setActiveSkill(detected);
    }
  }, [value, activeSkill, enabledSkills, setActiveSkill]);

  const skillCommands = useMemo<SlashCommand[]>(() => {
    return enabledSkills.map((skill) => ({
      trigger: `/skill:${skill.slug}`,
      desc: skill.description || `Execute ${skill.name} skill`,
      agent: skill.name,
      isSkill: true,
      skillSlug: skill.slug,
    }));
  }, [enabledSkills]);

  const allCommands = useMemo<SlashCommand[]>(() => {
    return [...commands, ...skillCommands];
  }, [commands, skillCommands]);

  const [popup, setPopup] = useState<PopupState | null>(null);
  const [agentMenuOpen, setAgentMenuOpen] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [awaitingSubmit, setAwaitingSubmit] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const agentMenuRef = useRef<HTMLDivElement | null>(null);
  const agentTriggerRef = useRef<HTMLButtonElement | null>(null);

  const setTextareaRef = useCallback(
    (el: HTMLTextAreaElement | null) => {
      textareaRef.current = el;
      if (inputRef) (inputRef as { current: HTMLTextAreaElement | null }).current = el;
    },
    [inputRef],
  );

  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const listboxId = `chat-composer-${uid}-listbox`;
  const hintId = `chat-composer-${uid}-hint`;
  const optionId = (i: number): string => `chat-composer-${uid}-option-${i}`;

  useEffect(() => {
    if (!agentMenuOpen) return;
    const onOutside = (e: MouseEvent) => {
      if (agentMenuRef.current && !agentMenuRef.current.contains(e.target as Node)) {
        setAgentMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setAgentMenuOpen(false);
        agentTriggerRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onOutside);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      window.removeEventListener('keydown', onKey);
    };
  }, [agentMenuOpen]);

  const popupKind = popup ? popup.kind : null;
  const query = popup ? popup.query : '';
  const lowered = query.toLowerCase();

  const filteredCommands = useMemo(
    () =>
      lowered
        ? allCommands.filter(
            (c) =>
              c.trigger.toLowerCase().includes(lowered) || c.desc.toLowerCase().includes(lowered),
          )
        : allCommands,
    [allCommands, lowered],
  );

  const filteredAgents = useMemo(
    () =>
      lowered
        ? mentionTargets.filter(
            (m) =>
              m.name.toLowerCase().includes(lowered) || m.mission.toLowerCase().includes(lowered),
          )
        : mentionTargets,
    [mentionTargets, lowered],
  );

  const count = popupKind === 'slash' ? filteredCommands.length : filteredAgents.length;
  const hasOptions = popup !== null && count > 0;
  const activeIndex = popup ? popup.activeIndex : -1;
  const activeId = hasOptions && activeIndex >= 0 ? optionId(activeIndex) : undefined;
  const listboxActive = hasOptions && (popup?.kind === 'mention' || commandsState === 'ready');

  const statusLine = ((): string | null => {
    if (!popup) return null;
    if (popup.kind === 'mention') return hasOptions ? null : `No agent matches “${query}”.`;
    if (commandsState === 'loading') return 'Loading commands…';
    if (commandsState === 'error') return commandsError || 'Agent commands are unavailable.';
    if (commands.length === 0) return 'No commands published for this workspace.';
    return hasOptions ? null : `No command matches “${query}”.`;
  })();

  const countAnnouncement =
    hasOptions && popup
      ? `${count} ${popup.kind === 'slash' ? 'commands' : 'agents'} available`
      : '';

  useEffect(() => {
    if (!popup) return;
    const t = detectTrigger(value);
    if (!t || t.start !== popup.start) setPopup(null);
  }, [value, popup]);

  useEffect(() => {
    if (awaitingSubmit && !busy) setAwaitingSubmit(false);
  }, [awaitingSubmit, busy]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_TEXTAREA_PX)}px`;
  }, [value]);

  useEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView({ block: 'nearest' });
  }, [activeId]);

  const length = value.length;
  const atLimit = maxLength > 0 && length >= maxLength;
  const nearLimit = maxLength > 0 && length >= maxLength * 0.9;
  const noModelsReady =
    availableModels !== undefined && !modelsLoading && availableModels.length === 0;
  const canSend = !noModelsReady && (value.trim().length > 0 || attachment !== null) && !atLimit;

  const handleInput = (v: string): void => {
    onChange(v);
    const t = detectTrigger(v);
    setPopup(t ? { kind: t.kind, query: t.query, start: t.start, activeIndex: 0 } : null);
  };

  const commit = (index: number): void => {
    if (!popup) return;
    const start = popup.start <= value.length ? popup.start : value.length;
    if (popup.kind === 'slash') {
      const c = filteredCommands[index];
      if (!c) return;
      onChange(`${value.slice(0, start)}${c.trigger} `);
      if (c.isSkill && c.skillSlug) {
        setActiveSkill(c.skillSlug);
      } else if (c.agent) {
        onSelectAgent(c.agent);
      }
    } else {
      const a = filteredAgents[index];
      if (!a) return;
      if (a.kind === 'skill') {
        const target = a.slug || a.name;
        onChange(`${value.slice(0, start)}@${target}: `);
        setActiveSkill(target);
      } else {
        onChange(`${value.slice(0, start)}@${a.name} `);
        onSelectAgent(a.name);
      }
    }
    setPopup(null);
    textareaRef.current?.focus();
  };

  const submit = (): void => {
    if (!canSend) return;
    setAwaitingSubmit(true);
    setPopup(null);
    onSubmit();
  };

  const moveActive = (delta: number): void => {
    if (!popup || !hasOptions) return;
    setPopup({ ...popup, activeIndex: (popup.activeIndex + delta + count) % count });
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>): void => {
    if (listboxActive) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        moveActive(1);
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        moveActive(-1);
        return;
      }
      if ((e.key === 'Enter' || e.key === 'Tab') && activeIndex >= 0) {
        e.preventDefault();
        commit(activeIndex);
        return;
      }
    }
    if (e.key === 'Escape' && popup) {
      e.preventDefault();
      setPopup(null);
      textareaRef.current?.focus();
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const agentOptions = useMemo((): MentionTarget[] => {
    const merged = new Map<string, string>();
    if (!mentionTargets.some((m) => m.name === 'auto')) merged.set('auto', 'Auto routing');
    for (const m of mentionTargets) {
      if (m.kind !== 'skill') {
        merged.set(m.name, m.mission);
      }
    }
    if (selectedAgent && !merged.has(selectedAgent)) merged.set(selectedAgent, 'Selected agent');
    return [...merged.entries()].map(([name, mission]) => ({ name, mission }));
  }, [mentionTargets, selectedAgent]);

  const activeModelOption = useMemo(
    () =>
      availableModels?.find(
        (m) => m.id === selectedModel && (!selectedProvider || m.provider === selectedProvider),
      ) ?? availableModels?.find((m) => m.id === selectedModel),
    [availableModels, selectedModel, selectedProvider],
  );
  const isAutoAgent = !selectedAgent || selectedAgent === 'auto';

  const rowClasses = (isActive: boolean): string =>
    `flex cursor-pointer items-center gap-2.5 px-3 py-2.5 text-left transition-colors motion-reduce:transition-none ${
      isActive ? 'bg-surface-hover' : 'bg-transparent hover:bg-surface-hover'
    }`;

  const badgeClasses =
    'flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-surface-200 text-xs font-medium text-text-secondary';

  return (
    <div className="shrink-0 bg-background pb-[env(safe-area-inset-bottom,0px)]">
      <div className="mx-auto w-full max-w-[768px] px-3 pb-3 pt-1 sm:px-4 md:px-6">
        {persistenceError ? (
          <div
            role="status"
            className="mb-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning-fg"
          >
            {persistenceError}
          </div>
        ) : null}

        <p role="status" className="sr-only">
          {countAnnouncement}
        </p>

        {popup ? (
          <div className="mb-2 overflow-hidden rounded-xl border border-border bg-surface-elevated shadow-elevated">
            {listboxActive && popup.kind === 'slash' ? (
              <div
                id={listboxId}
                role="listbox"
                aria-label="Slash commands"
                className="max-h-[220px] overflow-y-auto"
              >
                {filteredCommands.map((c, i) => (
                  <div
                    key={`${c.trigger}-${c.agent}`}
                    id={optionId(i)}
                    role="option"
                    aria-selected={i === activeIndex}
                    onMouseDown={(e) => {
                      e.preventDefault();
                      commit(i);
                    }}
                    onMouseEnter={() => setPopup((p) => (p ? { ...p, activeIndex: i } : p))}
                    className={rowClasses(i === activeIndex)}
                  >
                    {c.isSkill ? (
                      <span className="flex h-6 shrink-0 items-center justify-center rounded-md border border-border bg-surface-200 px-1.5 text-xs font-medium text-text">
                        Skill
                      </span>
                    ) : (
                      <span className={badgeClasses}>{monogram(c.trigger)}</span>
                    )}
                    <span className="shrink-0 font-mono text-xs text-text">{c.trigger}</span>
                    <span className="truncate text-xs text-text-dim">{c.desc}</span>
                  </div>
                ))}
              </div>
            ) : null}

            {listboxActive && popup.kind === 'mention' ? (
              <div
                id={listboxId}
                role="listbox"
                aria-label="Agents"
                className="max-h-[220px] overflow-y-auto"
              >
                {filteredAgents.map((a, i) => (
                  <div
                    key={`${a.name}-${a.kind || 'agent'}`}
                    id={optionId(i)}
                    role="option"
                    aria-selected={i === activeIndex}
                    onMouseDown={(e) => {
                      e.preventDefault();
                      commit(i);
                    }}
                    onMouseEnter={() => setPopup((p) => (p ? { ...p, activeIndex: i } : p))}
                    className={rowClasses(i === activeIndex)}
                  >
                    {a.kind === 'skill' ? (
                      <span className="flex h-6 shrink-0 items-center justify-center rounded-md border border-border bg-surface-200 px-1.5 text-xs font-medium text-text">
                        Skill
                      </span>
                    ) : (
                      <span className={badgeClasses}>{monogram(a.name)}</span>
                    )}
                    <span className="shrink-0 text-xs font-medium text-text">@{a.name}</span>
                    <span className="truncate text-xs text-text-dim">{a.mission}</span>
                  </div>
                ))}
              </div>
            ) : null}

            {!listboxActive ? (
              <p role="status" className="px-3 py-2.5 text-xs text-text-dim">
                {statusLine}
              </p>
            ) : null}
          </div>
        ) : null}

        {activeSkill && (
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-text-muted">Active skill:</span>
            <span
              className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-200 px-2.5 py-0.5 text-xs text-text"
              data-testid="active-skill-chip"
            >
              <ZapIcon size={11} className="text-text-muted" aria-hidden="true" />
              <span className="font-mono font-medium">/skill:{activeSkill}</span>
              <button
                type="button"
                onClick={() => {
                  setActiveSkill(null);
                  if (value.startsWith(`/skill:${activeSkill} `)) {
                    onChange(value.slice(`/skill:${activeSkill} `.length));
                  } else if (value.startsWith(`/skill:${activeSkill}`)) {
                    onChange(value.slice(`/skill:${activeSkill}`.length));
                  }
                }}
                className="ml-0.5 inline-flex items-center hover:opacity-75"
                aria-label={`Remove active skill ${activeSkill}`}
              >
                <XIcon size={11} aria-hidden="true" />
              </button>
            </span>
          </div>
        )}

        {attachment ? (
          <div className="mb-2 flex items-center gap-2 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs text-text">
            <span className="truncate">{attachment.name}</span>
            <button
              type="button"
              onClick={() => onAttachment(null)}
              className="ml-auto rounded p-0.5 text-text-dim transition-colors hover:bg-surface-hover hover:text-text motion-reduce:transition-none"
              aria-label="Remove attached file"
            >
              <XIcon size={13} aria-hidden="true" />
            </button>
          </div>
        ) : null}

        {selectedSquad.length > 0 && (
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-text-muted">Squad:</span>
            {selectedSquad.map((agentId) => (
              <span
                key={agentId}
                className="inline-flex items-center gap-1 rounded-full border border-border bg-surface-200 px-2 py-0.5 text-xs text-text"
              >
                <span>@{agentId}</span>
                {onToggleSquadAgent && (
                  <button
                    type="button"
                    onClick={() => onToggleSquadAgent(agentId)}
                    className="inline-flex items-center hover:opacity-75"
                    aria-label={`Remove @${agentId} from squad`}
                  >
                    <XIcon size={11} aria-hidden="true" />
                  </button>
                )}
              </span>
            ))}
          </div>
        )}

        {/* Unified Studio Composer Dock */}
        <div
          className={`rounded-2xl border bg-surface transition-colors motion-reduce:transition-none ${
            dragOver
              ? 'border-accent ring-2 ring-accent/20'
              : 'border-border focus-within:border-border-strong'
          }`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={(e) => {
            if (e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))
              return;
            setDragOver(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            const f = e.dataTransfer.files[0];
            if (f) onAttachment(f);
          }}
        >
          <input
            ref={fileInputRef}
            type="file"
            tabIndex={-1}
            aria-hidden="true"
            className="hidden"
            onChange={(e) => onAttachment(e.target.files?.[0] ?? null)}
          />

          <div className="px-4 pb-1 pt-3">
            <textarea
              ref={setTextareaRef}
              aria-label="Chat message"
              role="combobox"
              aria-expanded={listboxActive}
              aria-controls={listboxActive ? listboxId : undefined}
              aria-autocomplete="list"
              aria-activedescendant={activeId}
              aria-describedby={hintId}
              value={value}
              onChange={(e) => handleInput(e.target.value)}
              onKeyDown={onKeyDown}
              onPaste={(e) => {
                const f = e.clipboardData.files[0];
                if (f) onAttachment(f);
              }}
              rows={1}
              maxLength={maxLength}
              placeholder={
                noModelsReady
                  ? 'Connect an API key to start chatting'
                  : isAutoAgent
                    ? 'Ask anything…'
                    : `Message @${selectedAgent}`
              }
              className="max-h-[160px] min-h-[28px] w-full resize-none bg-transparent text-sm leading-relaxed text-text placeholder:text-text-dim focus:outline-hidden"
            />
          </div>

          <div className="flex items-center justify-between gap-1 px-2.5 pb-2.5 pt-1">
            <div className="flex min-w-0 items-center gap-0.5 sm:gap-1">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                aria-label="Attach file"
                title="Attach file"
                className="inline-flex h-10 w-10 sm:h-8 sm:w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-transparent text-text-muted transition-colors hover:border-border hover:bg-surface-hover hover:text-text motion-reduce:transition-none focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40"
              >
                <PlusIcon size={16} aria-hidden="true" />
              </button>

              {/* Agent / Auto Routing Popover */}
              <div className="relative inline-flex items-center" ref={agentMenuRef}>
                <button
                  ref={agentTriggerRef}
                  type="button"
                  onClick={() => setAgentMenuOpen((prev) => !prev)}
                  aria-haspopup="listbox"
                  aria-expanded={agentMenuOpen}
                  aria-label="Active agent"
                  title={isAutoAgent ? 'Routing: Auto' : `Routing: @${selectedAgent}`}
                  data-testid="chat-agent-selector-trigger"
                  className={`inline-flex h-10 min-w-10 sm:h-8 sm:min-w-8 shrink-0 items-center justify-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors motion-reduce:transition-none focus:outline-hidden focus-visible:ring-2 focus-visible:ring-accent/40 ${
                    !isAutoAgent || agentMenuOpen
                      ? 'border-border-strong bg-surface-200 text-text'
                      : 'border-transparent bg-transparent text-text-secondary hover:border-border hover:bg-surface-hover hover:text-text'
                  }`}
                >
                  {isAutoAgent ? (
                    <SparklesIcon
                      size={14}
                      className="shrink-0 text-text-muted"
                      aria-hidden="true"
                    />
                  ) : (
                    <CpuIcon size={14} className="shrink-0 text-text-muted" aria-hidden="true" />
                  )}
                  <span className="hidden max-w-[96px] truncate whitespace-nowrap xl:inline">
                    {isAutoAgent ? 'Auto' : `@${selectedAgent}`}
                  </span>
                  <ChevronDownIcon
                    size={12}
                    className={`hidden text-text-dim transition-transform duration-150 xl:inline ${agentMenuOpen ? 'rotate-180' : ''}`}
                    aria-hidden="true"
                  />
                </button>

                {agentMenuOpen && (
                  <div
                    role="listbox"
                    aria-label="Choose agent routing"
                    data-testid="chat-agent-selector-popover"
                    className="fixed left-3 right-3 bottom-24 z-50 max-h-[65vh] overflow-y-auto rounded-xl border border-border bg-surface-elevated p-1.5 shadow-elevated sm:absolute sm:left-0 sm:right-auto sm:bottom-full sm:mb-2 sm:top-auto sm:max-h-72 sm:w-64"
                  >
                    {agentOptions.map((a) => {
                      const active = (isAutoAgent && a.name === 'auto') || selectedAgent === a.name;
                      return (
                        <button
                          key={a.name}
                          type="button"
                          role="option"
                          aria-selected={active}
                          onClick={() => {
                            onSelectAgent(a.name);
                            setAgentMenuOpen(false);
                            agentTriggerRef.current?.focus();
                          }}
                          className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left transition-colors ${
                            active
                              ? 'bg-surface-hover text-text'
                              : 'text-text-secondary hover:bg-surface-hover hover:text-text'
                          }`}
                        >
                          <div className="min-w-0">
                            <div className="truncate text-xs font-medium text-text">
                              {a.name === 'auto' ? 'Auto' : `@${a.name}`}
                            </div>
                            <div className="truncate text-xs text-text-dim">{a.mission}</div>
                          </div>
                          {active && (
                            <CheckIcon
                              size={13}
                              className="shrink-0 text-text"
                              aria-hidden="true"
                            />
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {onToggleSquadAgent && onSelectSquad && (
                <ChatSquadPopover
                  selectedSquad={selectedSquad}
                  onToggleAgent={onToggleSquadAgent}
                  onSelectSquad={onSelectSquad}
                  catalog={catalog}
                  defaultOpen={defaultSquadOpen}
                  placement="up"
                />
              )}

              {onSelectModel && availableModels && (
                <ChatModelSelector
                  selectedModel={selectedModel ?? ''}
                  selectedProvider={selectedProvider}
                  onSelectModel={onSelectModel}
                  availableModels={availableModels}
                  providers={providers}
                  isLoading={modelsLoading}
                  modelsError={modelsError}
                  fetchedAt={modelsFetchedAt}
                  onRefresh={onRefreshModels}
                  defaultOpen={defaultModelsOpen}
                  placement="up"
                  workspaceId={workspaceId}
                />
              )}

              {onTemperatureChange && (
                <ChatStylePopover
                  temperature={temperature}
                  onTemperatureChange={onTemperatureChange}
                  supportsReasoningEffort={Boolean(activeModelOption?.supportsReasoningEffort)}
                  reasoningEffort={reasoningEffort}
                  onReasoningEffortChange={onReasoningEffortChange}
                  placement="up"
                />
              )}
            </div>

            <div className="flex shrink-0 items-center gap-1">
              {(length > 0 || nearLimit) && (
                <span
                  aria-live={nearLimit ? 'polite' : undefined}
                  className={`hidden whitespace-nowrap text-xs tabular-nums sm:inline ${
                    nearLimit
                      ? 'text-error-fg'
                      : length >= maxLength * 0.75
                        ? 'text-warning-fg'
                        : 'text-text-dim'
                  }`}
                >
                  {length}/{maxLength}
                </span>
              )}

              {onDurableModeChange && (
                <ChatSessionInspectorPopover
                  totalTokens={contextTotalTokens}
                  maxTokens={contextMaxTokens}
                  modelId={selectedModel ?? 'default'}
                  modelName={activeModelOption?.name}
                  durableMode={durableMode}
                  onDurableModeChange={onDurableModeChange}
                  durableUnavailable={durableUnavailable}
                  onCompact={onCompact}
                  isCompacting={isCompacting}
                  onToggleMemoryDrawer={onToggleMemoryDrawer}
                  placement="up"
                />
              )}

              {busy ? (
                <button
                  type="button"
                  aria-label="Stop generation"
                  title="Stop generating"
                  onClick={onStop}
                  className="flex h-10 w-10 sm:h-8 sm:w-8 shrink-0 items-center justify-center rounded-full bg-error text-error-on-solid transition-opacity hover:opacity-90 motion-reduce:transition-none"
                >
                  <span className="h-2.5 w-2.5 rounded-xs bg-current" />
                </button>
              ) : (
                <button
                  type="button"
                  aria-label="Send message"
                  onClick={submit}
                  disabled={!canSend}
                  className="flex h-10 w-10 sm:h-8 sm:w-8 shrink-0 items-center justify-center rounded-full bg-action text-action-fg transition-colors hover:bg-action-hover disabled:opacity-40 motion-reduce:transition-none"
                >
                  <ArrowUpIcon size={16} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>
        </div>

        <div id={hintId} className="sr-only">
          Enter sends your message. Shift plus Enter inserts a line break. Type @ to mention an
          agent or / to run a command.
        </div>

        <p role="status" className="sr-only">
          {busy ? (awaitingSubmit ? 'Sending your message' : 'The assistant is responding') : ''}
        </p>
      </div>
    </div>
  );
}
