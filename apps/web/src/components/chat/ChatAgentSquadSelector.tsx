'use client';

import React from 'react';
import { CheckIcon, PlusIcon, ZapIcon } from '@vaeloom/ui-kit';

export interface SpecialistAgentDef {
  id: string;
  name: string;
  role: string;
  color: string;
  badgeClass: string;
  description: string;
}

export const SQUAD_PRESETS = [
  {
    id: 'executive_search',
    name: 'Full Executive Search',
    label: 'Executive Search',
    description:
      'Executive resume framing, leadership narrative, and behavioral interview strategy.',
    badge: 'Executive',
    agentIds: ['career', 'resume'],
  },
  {
    id: 'ats_screener',
    name: 'ATS & Technical Screener',
    label: 'ATS & Resume Duo',
    description: 'Parseability audit, keyword density review, and qualification alignment.',
    badge: 'Technical & ATS',
    agentIds: ['ats', 'resume'],
  },
  {
    id: 'career_transition',
    name: 'Career Transition & Market Scout',
    label: 'Job Hunt Blitz',
    description: 'Transferable strengths, verified hiring portals, and concise recruiter outreach.',
    badge: 'Market',
    agentIds: ['job_search', 'career', 'application'],
  },
  {
    id: 'enterprise_squad',
    name: 'Multi-Agent Campaign Squad',
    label: 'Campaign Squad',
    description: 'Parallel planning, job discovery, resume tailoring, ATS scoring, and updates.',
    badge: 'Parallel',
    agentIds: ['planning', 'job_search', 'resume', 'ats', 'slack'],
  },
] as const;

export const SPECIALIST_AGENTS: SpecialistAgentDef[] = [
  {
    id: 'resume',
    name: 'Resume Specialist',
    role: 'Document tailoring',
    color: 'rgb(var(--domain-career))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Tailors resumes to job targets with quantifiable achievements and formatting.',
  },
  {
    id: 'ats',
    name: 'ATS Auditor',
    role: 'Score & keywords',
    color: 'rgb(var(--domain-memory))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Audits semantic keyword density, parseability, and heading compatibility.',
  },
  {
    id: 'job_search',
    name: 'Job Search Scout',
    role: 'Market sourcing',
    color: 'rgb(var(--domain-agents))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Finds verified openings, validates application links, and extracts requirements.',
  },
  {
    id: 'career',
    name: 'Career Strategist',
    role: 'Interview & paths',
    color: 'rgb(var(--domain-docs))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Executive interview coaching, compensation framing, and career roadmaps.',
  },
  {
    id: 'application',
    name: 'Application Agent',
    role: 'Submissions & outreach',
    color: 'rgb(var(--domain-ops))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Tailors cover letters, prepares portfolio briefs, and drafts recruiter messages.',
  },
  {
    id: 'slack',
    name: 'Slack Coordinator',
    role: 'Team communication',
    color: 'rgb(var(--domain-chat))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description:
      'Coordinates channel updates, interview broadcasts, and team status notifications.',
  },
  {
    id: 'planning',
    name: 'Planning Agent',
    role: 'Roadmaps & milestones',
    color: 'rgb(var(--domain-tools))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description:
      'Synthesizes structured career roadmaps, milestones, and strategic learning goals.',
  },
];

export interface ChatAgentSquadSelectorProps {
  selectedSquad: string[];
  onToggleAgent: (agentId: string) => void;
  onSelectSquad: (squad: string[]) => void;
}

export function ChatAgentSquadSelector({
  selectedSquad,
  onToggleAgent,
  onSelectSquad,
}: ChatAgentSquadSelectorProps): React.JSX.Element {
  const isMultiAgent = selectedSquad.length > 1;

  const presets = [
    { label: 'Single agent (Auto)', squad: [] as readonly string[] },
    ...SQUAD_PRESETS.map((p) => ({ label: p.label, squad: p.agentIds })),
  ];

  return (
    <div className="space-y-3 p-3 rounded-xl border border-border bg-surface">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xs font-semibold text-text flex items-center gap-1.5">
            Specialist agent squad
            {isMultiAgent && (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-xs bg-surface-200 text-text border border-border">
                <ZapIcon size={11} aria-hidden="true" />
                Parallel ({selectedSquad.length})
              </span>
            )}
          </h2>
          <p className="text-xs text-text-muted">
            Select specialists to run in parallel and combine their findings.
          </p>
        </div>

        {/* Quick presets */}
        <div className="flex items-center gap-1 flex-wrap">
          {presets.map((preset) => {
            const isPresetActive =
              (preset.squad.length === 0 && selectedSquad.length === 0) ||
              (preset.squad.length > 0 &&
                preset.squad.length === selectedSquad.length &&
                preset.squad.every((a) => selectedSquad.includes(a)));

            return (
              <button
                key={preset.label}
                type="button"
                onClick={() => onSelectSquad([...preset.squad])}
                className={`px-2 py-0.5 rounded text-xs font-medium border transition-colors ${
                  isPresetActive
                    ? 'border-action bg-action text-action-fg'
                    : 'border-border bg-surface-100 text-text-secondary hover:text-text hover:bg-surface-hover'
                }`}
              >
                {preset.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Specialist Agent Pills */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
        {SPECIALIST_AGENTS.map((agent) => {
          const isSelected = selectedSquad.includes(agent.id);

          return (
            <button
              key={agent.id}
              type="button"
              onClick={() => onToggleAgent(agent.id)}
              className={`text-left p-2.5 rounded-lg border transition-colors flex items-start gap-2.5 ${
                isSelected
                  ? 'border-border-strong bg-surface-hover'
                  : 'border-border bg-surface-100 hover:border-border-strong hover:bg-surface-hover'
              }`}
              data-testid={`squad-agent-toggle-${agent.id}`}
              aria-pressed={isSelected}
            >
              <div
                className="w-2.5 h-2.5 rounded-full shrink-0 mt-1"
                style={{ backgroundColor: agent.color }}
                aria-hidden="true"
              />
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-semibold text-text truncate">{agent.name}</span>
                  <span className="inline-flex items-center gap-0.5 text-xs text-text-muted shrink-0">
                    {isSelected ? (
                      <>
                        <CheckIcon size={11} aria-hidden="true" />
                        <span>Active</span>
                      </>
                    ) : (
                      <>
                        <PlusIcon size={11} aria-hidden="true" />
                        <span>Add</span>
                      </>
                    )}
                  </span>
                </div>
                <p className="text-xs text-text-muted mt-0.5">{agent.role}</p>
                <p className="text-xs text-text-dim line-clamp-2 mt-1">{agent.description}</p>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
