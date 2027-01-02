'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { ConfirmationDialog, ErrorState } from '@vaeloom/ui-kit';
import { ExecutionTimeline } from '@/components/execution/ExecutionTimeline';
import { useRealtime } from '@/components/providers/RealtimeProvider';
import { useChatAutoScroll } from '@/hooks/useChatAutoScroll';
import { ChatComposer } from './ChatComposer';
import { ChatEmptyState } from './ChatEmptyState';
import { ChatHeader } from './ChatHeader';
import { ChatMessageList } from './ChatMessageList';
import { ChatThreadRail } from './ChatThreadRail';
import { ChatMemoryDrawer } from './ChatMemoryDrawer';
import { useChatStore } from './chat-store';
import { useWorkspaceCapabilities } from '@/hooks/useWorkspace';
import { getAgentForSkill } from '@/components/capabilities/skills/SkillIntegrationBar';
import { MAX_INPUT_LENGTH, type ChatSkill, type MentionTarget } from './types';

export function ChatWindow({ workspaceId }: { workspaceId: string }) {
  const store = useChatStore(workspaceId);
  const searchParams = useSearchParams();
  const docId = searchParams?.get('docId');
  const docName = searchParams?.get('docName');
  const paramPrompt = searchParams?.get('prompt');
  const paramAgent = searchParams?.get('agent');
  const paramSkill = searchParams?.get('skill');
  const paramSquad = searchParams?.get('squad');
  const paramModels = searchParams?.get('models');
  const [activeSkill, setActiveSkill] = useState<string | null>(null);
  const [pendingPrefill, setPendingPrefill] = useState<{
    prompt: string;
    signature: string;
  } | null>(null);
  const resolvedPrefillRef = useRef<string | null>(null);
  const { status: connectionStatus } = useRealtime();

  const { skills: rawSkills } = useWorkspaceCapabilities(workspaceId);

  const enabledSkills = useMemo<ChatSkill[]>(() => {
    return (rawSkills ?? [])
      .filter((s) => s.enabled)
      .map((s) => ({
        id: s.id,
        name: s.name,
        slug: s.slug || s.name.toLowerCase().replace(/[^a-z0-9-_]/g, '-'),
        description: s.description || `Skill: ${s.name}`,
        triggers: s.triggers,
        enabled: s.enabled,
        requiredScope: s.requiredScope,
      }));
  }, [rawSkills]);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [railCollapsed, setRailCollapsed] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (docName && store.catalogState === 'ready') {
      const hasDocumentAgent = store.catalog.some((a) => a.name === 'document');
      if (hasDocumentAgent) {
        store.setSelectedAgent('document');
      }
      if (!store.input) {
        store.setInput(`Analyze document "${docName}" (id: ${docId || ''}): `);
        inputRef.current?.focus();
      }
    }
  }, [docName, docId, store.catalogState]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const signature = `${paramSkill ?? ''}|${paramPrompt ?? ''}|${paramAgent ?? ''}`;
    if (paramSkill) {
      const cleanSlug = paramSkill.replace(/^skill:/, '').trim();
      if (cleanSlug) {
        setActiveSkill(cleanSlug);
        const matchedSkill = enabledSkills.find(
          (s) => s.slug === cleanSlug || s.name.toLowerCase() === cleanSlug.toLowerCase(),
        );
        if (matchedSkill) {
          const associatedAgent = getAgentForSkill(matchedSkill.name);
          if (associatedAgent && !paramAgent) {
            store.setSelectedAgent(associatedAgent.id);
          }
        }
        let promptToSet = `/skill:${cleanSlug} `;
        if (paramPrompt) {
          promptToSet = paramPrompt.startsWith(`/skill:${cleanSlug}`)
            ? paramPrompt
            : `/skill:${cleanSlug} ${paramPrompt}`;
        }
        if (!store.input) {
          store.setInput(promptToSet);
          inputRef.current?.focus();
        } else if (store.input !== promptToSet && resolvedPrefillRef.current !== signature) {
          setPendingPrefill((prev) => prev ?? { prompt: promptToSet, signature });
        }
      }
    } else {
      if (paramAgent) {
        store.setSelectedAgent(paramAgent);
      }
      if (paramPrompt && !store.input) {
        store.setInput(paramPrompt);
        inputRef.current?.focus();
      } else if (
        paramPrompt &&
        store.input !== paramPrompt &&
        resolvedPrefillRef.current !== signature
      ) {
        setPendingPrefill((prev) => prev ?? { prompt: paramPrompt, signature });
      }
    }
  }, [paramSkill, paramPrompt, paramAgent, enabledSkills]); // eslint-disable-line react-hooks/exhaustive-deps

  const resolvePendingPrefill = useCallback(
    (apply: boolean) => {
      if (!pendingPrefill) return;
      resolvedPrefillRef.current = pendingPrefill.signature;
      if (apply) {
        store.setInput(pendingPrefill.prompt);
        inputRef.current?.focus();
      }
      setPendingPrefill(null);
    },
    [pendingPrefill, store],
  );

  const streaming = store.messages.some((m) => m.status === 'streaming');
  const { handleScroll, scrollToBottom, showNewMessages } = useChatAutoScroll(
    scrollRef,
    [store.messages, store.busy],
    { streaming, resetKey: store.activeId },
  );

  const canonicalAgents = useMemo(
    () => store.catalog.filter((a) => a.isCanonical),
    [store.catalog],
  );

  const mentionTargets = useMemo<MentionTarget[]>(() => {
    const colors = new Map(store.commands.map((c) => [c.agent, c.color]));
    const agentTargets: MentionTarget[] = canonicalAgents.map((a) => ({
      name: a.name,
      mission: a.mission,
      color: colors.get(a.name),
      kind: 'agent',
    }));

    const skillTargets: MentionTarget[] = enabledSkills.map((s) => ({
      name: s.slug || s.name,
      mission: s.description || `Skill: ${s.name}`,
      kind: 'skill',
      slug: s.slug || s.name,
    }));

    return [...agentTargets, ...skillTargets];
  }, [canonicalAgents, store.commands, enabledSkills]);

  const agentColors = useMemo(() => {
    const map: Record<string, string> = {};
    for (const c of store.commands) {
      if (c.color && !map[c.agent]) map[c.agent] = c.color;
    }
    return map;
  }, [store.commands]);

  const activeThreadTitle = useMemo(() => {
    const active = store.threads.find((t) => t.id === store.activeId);
    if (!active || active.messages.length === 0) return undefined;
    return active.title;
  }, [store.threads, store.activeId]);

  const { copyMessage, decideProposal, send } = store;

  const handleSend = useCallback((text?: string) => void send(text), [send]);
  const handleCopy = useCallback((messageId: string) => void copyMessage(messageId), [copyMessage]);
  const handleDecide = useCallback(
    (messageId: string, index: number, decision: 'approve' | 'reject') => {
      void decideProposal(messageId, index, decision);
    },
    [decideProposal],
  );

  const activeModelOption = useMemo(
    () =>
      store.availableModels.find(
        (m) =>
          m.id === store.selectedModel &&
          (!store.selectedProvider || m.provider === store.selectedProvider),
      ) ?? store.availableModels.find((m) => m.id === store.selectedModel),
    [store.availableModels, store.selectedModel, store.selectedProvider],
  );
  const contextMaxTokens = activeModelOption?.maxTokens ?? undefined;

  const contextTotalTokens = useMemo(() => {
    const lastMsgWithUsage = [...store.messages].reverse().find((m) => m.tokenUsage?.totalTokens);
    if (lastMsgWithUsage?.tokenUsage?.totalTokens) {
      return lastMsgWithUsage.tokenUsage.totalTokens;
    }
    const totalChars = store.messages.reduce((sum, m) => sum + (m.text?.length || 0), 0);
    return Math.max(0, Math.ceil(totalChars / 3.8));
  }, [store.messages]);

  if (
    store.conversationsState === 'error' &&
    (store.loadErrorStatus === 403 || store.loadErrorStatus === 404)
  ) {
    return (
      <div className="flex h-full w-full items-center justify-center bg-background px-6">
        <div className="w-full max-w-md space-y-4 text-center">
          <ErrorState
            title={
              store.loadErrorStatus === 403
                ? 'Access denied to this workspace'
                : 'Workspace not found'
            }
            message={
              store.loadErrorStatus === 403
                ? 'Your signed-in account does not have permission to open this workspace.'
                : 'This workspace no longer exists or the URL is incorrect.'
            }
          />
          <Link href="/workspace" className="btn-secondary btn-sm inline-flex">
            Go to your workspaces
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full w-full overflow-hidden bg-background">
      <ChatThreadRail
        threads={store.threads}
        activeId={store.activeId}
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
        desktopCollapsed={railCollapsed}
        onToggleDesktopCollapse={() => setRailCollapsed((v) => !v)}
        onSelect={store.selectThread}
        onNew={() => store.newThread({ agent: store.selectedAgent })}
        onRename={store.renameThread}
        onDelete={store.deleteThread}
        onClear={store.clearThread}
      />

      <div className="flex min-w-0 flex-1 flex-col bg-background">
        <ChatHeader
          workspaceId={workspaceId}
          activeThreadTitle={activeThreadTitle}
          connectionStatus={connectionStatus}
          drawerOpen={drawerOpen}
          onToggleDrawer={() => setDrawerOpen((v) => !v)}
          railCollapsed={railCollapsed}
          onExpandRail={() => setRailCollapsed(false)}
          onNewChat={() => store.newThread({ agent: store.selectedAgent })}
        />

        <div className="relative flex min-h-0 flex-1 flex-col">
          {store.workflowId && (
            <div className="mx-auto w-full max-w-[768px] shrink-0 px-4 pt-4 md:px-6">
              <ExecutionTimeline
                workflowId={store.workflowId}
                agentName={store.selectedAgent !== 'auto' ? store.selectedAgent : undefined}
                ragStatus={store.ragStatus}
              />
            </div>
          )}

          <ChatMessageList
            messages={store.messages}
            busy={store.busy}
            agentColors={agentColors}
            scrollRef={scrollRef}
            onScroll={handleScroll}
            showNewMessages={showNewMessages}
            scrollToNewest={() => scrollToBottom('smooth')}
            emptyState={
              <ChatEmptyState
                commandsError={store.commandsState === 'error' ? store.commandsError : undefined}
                commandsState={store.commandsState}
                onSend={(text) => void store.send(text)}
                workspaceId={workspaceId}
                hasModels={store.availableModels.length > 0}
                modelsLoading={store.modelsLoading}
                modelsError={store.modelsError}
                providers={store.providers}
                onRefreshModels={() => void store.refreshModels()}
              />
            }
            onCopy={handleCopy}
            onRetry={store.retry}
            onEdit={store.editUserMessage}
            onDelete={store.deleteMessage}
            onDecide={handleDecide}
            onSend={handleSend}
            onPinToMemory={store.pinMessageToMemory}
          />
        </div>

        <ChatComposer
          value={store.input}
          onChange={store.setInput}
          onSubmit={handleSend}
          onStop={store.stop}
          busy={store.busy}
          commands={store.commands}
          commandsState={store.commandsState}
          {...(store.commandsError ? { commandsError: store.commandsError } : {})}
          mentionTargets={mentionTargets}
          selectedAgent={store.selectedAgent}
          onSelectAgent={store.setSelectedAgent}
          attachment={store.attachment}
          onAttachment={store.setAttachment}
          maxLength={MAX_INPUT_LENGTH}
          persistenceError={store.persistenceError}
          inputRef={inputRef}
          selectedSquad={store.selectedSquad}
          onToggleSquadAgent={store.toggleSquadAgent}
          onSelectSquad={store.setSelectedSquad}
          defaultSquadOpen={paramSquad === 'open'}
          catalog={store.catalog}
          selectedModel={store.selectedModel}
          selectedProvider={store.selectedProvider}
          onSelectModel={store.setSelectedModel}
          availableModels={store.availableModels}
          providers={store.providers}
          modelsLoading={store.modelsLoading}
          modelsError={store.modelsError}
          modelsFetchedAt={store.modelsFetchedAt}
          onRefreshModels={() => void store.refreshModels()}
          defaultModelsOpen={paramModels === 'open'}
          temperature={store.temperature}
          onTemperatureChange={store.setTemperature}
          reasoningEffort={store.reasoningEffort}
          onReasoningEffortChange={store.setReasoningEffort}
          workspaceId={workspaceId}
          durableMode={store.durableMode}
          onDurableModeChange={store.setDurableMode}
          durableUnavailable={store.durableUnavailable}
          contextTotalTokens={contextTotalTokens}
          contextMaxTokens={contextMaxTokens}
          onCompact={store.compactThreadHistory}
          isCompacting={store.isCompacting}
          onToggleMemoryDrawer={() => store.setIsMemoryDrawerOpen(true)}
          enabledSkills={enabledSkills}
          activeSkill={activeSkill}
          onActiveSkillChange={setActiveSkill}
        />

        <ChatMemoryDrawer
          isOpen={store.isMemoryDrawerOpen}
          onClose={() => store.setIsMemoryDrawerOpen(false)}
          workspaceId={workspaceId}
          onRecallContext={(ctx) => store.setInput(store.input ? `${store.input}\n\n${ctx}` : ctx)}
        />

        <ConfirmationDialog
          isOpen={pendingPrefill !== null}
          onClose={() => resolvePendingPrefill(false)}
          onConfirm={() => resolvePendingPrefill(true)}
          title="Replace your draft?"
          message="Launching from this link will replace your current chat draft with the skill prompt."
          confirmLabel="Replace draft"
          cancelLabel="Keep draft"
          variant="warning"
        />
      </div>
    </div>
  );
}

export default ChatWindow;
