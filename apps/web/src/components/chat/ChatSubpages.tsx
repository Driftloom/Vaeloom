'use client';

import React from 'react';
import {
  CheckIcon,
  ChevronRightIcon,
  DatabaseIcon,
  MessageIcon,
  UsersIcon,
  ZapIcon,
} from '@vaeloom/ui-kit';
import type { ChatTab, ModelOption } from './types';
import { SPECIALIST_AGENTS, SQUAD_PRESETS as SHARED_SQUAD_PRESETS } from './ChatAgentSquadSelector';

export interface ChatSubpagesNavProps {
  activeTab: ChatTab;
  onTabChange: (tab: ChatTab) => void;
}

export function ChatSubpagesNav({
  activeTab,
  onTabChange,
}: ChatSubpagesNavProps): React.JSX.Element {
  const tabs: Array<{ id: ChatTab; label: string; icon: React.ReactNode }> = [
    { id: 'stream', label: 'Chat', icon: <MessageIcon size={14} aria-hidden="true" /> },
    { id: 'squads', label: 'Squads', icon: <UsersIcon size={14} aria-hidden="true" /> },
    { id: 'models', label: 'Models', icon: <ZapIcon size={14} aria-hidden="true" /> },
    { id: 'memory', label: 'Memory', icon: <DatabaseIcon size={14} aria-hidden="true" /> },
  ];

  return (
    <nav
      className="flex items-center gap-1 border-b border-border-subtle bg-surface px-3 sm:px-4 py-1.5 overflow-x-auto no-scrollbar"
      aria-label="Chat Subpage Navigation"
      role="tablist"
    >
      {tabs.map((tab) => {
        const isActive = activeTab === tab.id;
        return (
          <button
            key={tab.id}
            role="tab"
            aria-selected={isActive}
            aria-controls={isActive ? `panel-${tab.id}` : undefined}
            id={`tab-${tab.id}`}
            onClick={() => onTabChange(tab.id)}
            className={`flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium transition-colors shrink-0 ${
              isActive
                ? 'bg-surface-200 text-text border border-border'
                : 'text-text-secondary hover:text-text hover:bg-surface-hover border border-transparent'
            }`}
            data-testid={`subpage-tab-${tab.id}`}
          >
            <span className={isActive ? 'text-text' : 'text-text-muted'}>{tab.icon}</span>
            <span>{tab.label}</span>
          </button>
        );
      })}
    </nav>
  );
}

export interface SquadPreset {
  id: string;
  name: string;
  description: string;
  badge: string;
  agentIds: readonly string[];
}

export const SQUAD_PRESETS: SquadPreset[] = SHARED_SQUAD_PRESETS.map((p) => ({
  id: p.id,
  name: p.name,
  description: p.description,
  badge: p.badge,
  agentIds: p.agentIds,
}));

export interface AgentSquadsViewProps {
  selectedSquad: string[];
  onToggleAgent: (agentId: string) => void;
  onSelectSquad: (squad: string[]) => void;
  onActivateSquad?: () => void;
}

export function AgentSquadsView({
  selectedSquad,
  onToggleAgent,
  onSelectSquad,
  onActivateSquad,
}: AgentSquadsViewProps): React.JSX.Element {
  return (
    <div className="flex-1 overflow-y-auto p-4 md:p-6 space-y-6 max-w-5xl mx-auto w-full">
      <div className="border-b border-border-subtle pb-4 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-text">Specialist agent squads</h2>
          <p className="text-xs text-text-muted mt-1">
            Combine specialist agents to run in parallel and return one combined answer.
          </p>
        </div>
        {onActivateSquad && (
          <button
            type="button"
            onClick={onActivateSquad}
            className="btn-primary btn-sm self-start md:self-auto gap-1.5"
          >
            <MessageIcon size={14} aria-hidden="true" />
            <span>Use squad in chat</span>
          </button>
        )}
      </div>

      {/* Preset Squad Configurations */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold text-text-muted">Presets</h3>
          <span className="text-xs text-text-dim tabular-nums">
            Selected: {selectedSquad.length} {selectedSquad.length === 1 ? 'agent' : 'agents'}
          </span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
          {SQUAD_PRESETS.map((preset) => {
            const isMatch =
              preset.agentIds.length === selectedSquad.length &&
              preset.agentIds.every((id) => selectedSquad.includes(id));
            return (
              <div
                key={preset.id}
                className={`p-3.5 rounded-xl border transition-colors flex flex-col justify-between ${
                  isMatch
                    ? 'border-border-strong bg-surface-hover'
                    : 'border-border bg-surface hover:bg-surface-hover/70'
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2 mb-1.5">
                    <span className="text-xs font-semibold text-text">{preset.name}</span>
                    <span className="text-[11px] px-1.5 py-0.5 rounded bg-surface-200 border border-border text-text-muted shrink-0">
                      {preset.badge}
                    </span>
                  </div>
                  <p className="text-xs text-text-muted leading-relaxed mb-3">
                    {preset.description}
                  </p>
                </div>
                <button
                  type="button"
                  aria-label={`Select ${preset.name}`}
                  onClick={() => onSelectSquad([...preset.agentIds])}
                  className={`w-full py-1.5 rounded-lg text-xs font-medium border transition-colors inline-flex items-center justify-center gap-1 ${
                    isMatch
                      ? 'border-action bg-action text-action-fg'
                      : 'border-border bg-surface-100 hover:bg-surface-200 text-text'
                  }`}
                >
                  {isMatch && <CheckIcon size={12} aria-hidden="true" />}
                  <span>{isMatch ? 'Active preset' : 'Apply preset'}</span>
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Execution flow note */}
      <div className="px-3.5 py-2.5 rounded-xl border border-border bg-surface flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5 text-text">
          <span className="font-medium">Flow:</span>
          <span className="text-text-secondary">Parallel agent runs</span>
          <ChevronRightIcon size={12} className="text-text-dim" aria-hidden="true" />
          <span className="text-text-secondary">Combined summary</span>
          <ChevronRightIcon size={12} className="text-text-dim" aria-hidden="true" />
          <span className="text-success-fg font-medium">Final answer</span>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {SPECIALIST_AGENTS.map((agent) => {
          const isSelected = selectedSquad.includes(agent.id);
          return (
            <div
              key={agent.id}
              className={`p-4 rounded-xl border transition-colors flex flex-col justify-between ${
                isSelected ? 'border-border-strong bg-surface-hover' : 'border-border bg-surface'
              }`}
            >
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className="w-2.5 h-2.5 rounded-full shrink-0"
                      style={{ backgroundColor: agent.color }}
                      aria-hidden="true"
                    />
                    <h3 className="text-sm font-semibold text-text truncate">{agent.name}</h3>
                  </div>
                  <span
                    className={`text-[11px] px-2 py-0.5 rounded border shrink-0 ${agent.badgeClass}`}
                  >
                    {agent.role}
                  </span>
                </div>
                <p className="text-xs text-text-muted leading-relaxed">{agent.description}</p>
              </div>

              <div className="pt-4 mt-4 border-t border-border-subtle flex items-center justify-between">
                <span className="text-xs text-text-dim">
                  {isSelected ? 'Active in squad' : 'Inactive'}
                </span>
                <button
                  type="button"
                  onClick={() => onToggleAgent(agent.id)}
                  className={`px-3 py-1 rounded-lg text-xs font-medium border transition-colors ${
                    isSelected
                      ? 'border-action bg-action text-action-fg'
                      : 'border-border bg-surface-100 text-text hover:bg-surface-hover'
                  }`}
                >
                  {isSelected ? 'Remove' : 'Add to squad'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export interface ModelMatrixViewProps {
  availableModels: ModelOption[];
  selectedModel: string;
  onSelectModel: (modelId: string) => void;
  temperature: number;
  onTemperatureChange: (temp: number) => void;
  onSelectAndReturn?: () => void;
}

export function ModelMatrixView({
  availableModels,
  selectedModel,
  onSelectModel,
  temperature,
  onTemperatureChange,
  onSelectAndReturn,
}: ModelMatrixViewProps): React.JSX.Element {
  return (
    <div className="flex-1 overflow-y-auto p-4 md:p-6 space-y-6 max-w-5xl mx-auto w-full">
      <div className="border-b border-border-subtle pb-4 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-text">Models</h2>
          <p className="text-xs text-text-muted mt-1">
            Choose a default model and response style for this workspace.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-text-muted px-2.5 py-1 rounded-lg border border-border bg-surface">
            Active: <span className="font-mono font-medium text-text">{selectedModel}</span>
          </span>
        </div>
      </div>

      {/* Real-time Parameter Tuner Bar */}
      <div className="p-4 rounded-xl border border-border bg-surface space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-xs font-semibold text-text">Response temperature</h3>
            <p className="text-xs text-text-muted mt-0.5">
              Lower values stay focused and predictable; higher values allow more variation.
            </p>
          </div>
          <span className="font-mono text-xs font-medium text-text px-2 py-0.5 rounded bg-surface-200 border border-border tabular-nums">
            {temperature.toFixed(2)}
          </span>
        </div>

        <div className="flex flex-col sm:flex-row sm:items-center gap-4 pt-1">
          <div className="flex-1 flex items-center gap-3">
            <span className="text-xs text-text-dim font-mono">0.0</span>
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              value={temperature}
              onChange={(e) => onTemperatureChange(parseFloat(e.target.value))}
              className="flex-1 accent-action cursor-pointer h-1.5 bg-surface-200 rounded-lg"
              aria-label="Model Temperature"
            />
            <span className="text-xs text-text-dim font-mono">1.0</span>
          </div>

          {/* Quick Presets (aligned with ChatModelSelector) */}
          <div className="flex items-center gap-1.5 shrink-0">
            {[
              { label: 'Precise (0.2)', val: 0.2 },
              { label: 'Balanced (0.7)', val: 0.7 },
              { label: 'Creative (0.9)', val: 0.9 },
            ].map((preset) => (
              <button
                key={preset.label}
                type="button"
                aria-label={preset.label}
                onClick={() => onTemperatureChange(preset.val)}
                className={`px-2.5 py-1 rounded-lg text-xs font-medium border transition-colors ${
                  Math.abs(temperature - preset.val) < 0.05
                    ? 'border-action bg-action text-action-fg'
                    : 'border-border bg-surface-100 hover:bg-surface-hover text-text-secondary'
                }`}
              >
                {preset.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {availableModels.map((model) => {
          const isSelected = model.id === selectedModel;
          const inPer1m =
            model.inputCostPer1m ??
            (model.costPer1kInput !== undefined ? model.costPer1kInput * 1000 : undefined);
          const outPer1m =
            model.outputCostPer1m ??
            (model.costPer1kOutput !== undefined ? model.costPer1kOutput * 1000 : undefined);
          return (
            <div
              key={model.id}
              className={`p-4 rounded-xl border transition-colors flex flex-col justify-between ${
                isSelected ? 'border-border-strong bg-surface-hover' : 'border-border bg-surface'
              }`}
            >
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-text">{model.name}</h3>
                  <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-surface-200 border border-border text-text-secondary shrink-0">
                    {model.provider}
                  </span>
                </div>
                <div className="text-xs text-text-muted flex gap-3">
                  <span>Tier: {model.tier}</span>
                  {model.maxTokens && <span>Ctx: {Math.round(model.maxTokens / 1000)}k</span>}
                </div>
                {model.description && (
                  <p className="text-xs text-text-dim leading-relaxed">{model.description}</p>
                )}
                {(inPer1m !== undefined || outPer1m !== undefined) && (
                  <div className="text-xs font-mono text-text-dim pt-1 tabular-nums">
                    ${inPer1m?.toFixed(2) ?? '0.00'} / ${outPer1m?.toFixed(2) ?? '0.00'} per 1M
                    tokens
                  </div>
                )}
              </div>

              <div className="pt-4 mt-4 border-t border-border-subtle flex items-center justify-between">
                <span className="text-xs text-text-dim inline-flex items-center gap-1">
                  {isSelected && (
                    <CheckIcon size={12} className="text-success-fg" aria-hidden="true" />
                  )}
                  <span>{isSelected ? 'Default model' : 'Available'}</span>
                </span>
                <button
                  type="button"
                  onClick={() => {
                    onSelectModel(model.id);
                    onSelectAndReturn?.();
                  }}
                  className={`px-3 py-1 rounded-lg text-xs font-medium border transition-colors ${
                    isSelected
                      ? 'border-action bg-action text-action-fg'
                      : 'border-border bg-surface-100 text-text hover:bg-surface-hover'
                  }`}
                >
                  {isSelected ? 'Selected' : 'Select'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
