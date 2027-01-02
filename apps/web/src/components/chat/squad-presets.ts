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
    name: 'Executive Search',
    label: 'Executive Search',
    description: 'Resume framing, career narrative, and interview prep.',
    badge: 'Executive',
    agentIds: ['career', 'resume'],
  },
  {
    id: 'ats_screener',
    name: 'ATS & Resume Duo',
    label: 'ATS & Resume Duo',
    description: 'Parseability audit, keyword gaps, and resume tailoring.',
    badge: 'ATS',
    agentIds: ['ats', 'resume'],
  },
  {
    id: 'career_transition',
    name: 'Job Hunt Blitz',
    label: 'Job Hunt Blitz',
    description: 'Role discovery, career strategy, and application drafts.',
    badge: 'Market',
    agentIds: ['job_search', 'career', 'application'],
  },
  {
    id: 'enterprise_squad',
    name: 'Campaign Squad',
    label: 'Campaign Squad',
    description: 'Planning, job search, resume tailoring, ATS audit, and updates.',
    badge: 'Multi-agent',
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
    description: 'Tailors resumes to target roles using your verified experience.',
  },
  {
    id: 'ats',
    name: 'ATS Auditor',
    role: 'Score & keywords',
    color: 'rgb(var(--domain-memory))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Checks keyword coverage, formatting, and parseability.',
  },
  {
    id: 'job_search',
    name: 'Job Search Scout',
    role: 'Role discovery',
    color: 'rgb(var(--domain-agents))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Finds open roles and summarizes requirements.',
  },
  {
    id: 'career',
    name: 'Career Strategist',
    role: 'Interviews & paths',
    color: 'rgb(var(--domain-docs))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Helps plan interviews, positioning, and next career steps.',
  },
  {
    id: 'application',
    name: 'Application Agent',
    role: 'Cover letters & outreach',
    color: 'rgb(var(--domain-ops))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Drafts cover letters and recruiter outreach for your review.',
  },
  {
    id: 'slack',
    name: 'Slack Coordinator',
    role: 'Team updates',
    color: 'rgb(var(--domain-chat))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Prepares concise updates for connected team channels.',
  },
  {
    id: 'planning',
    name: 'Planning Agent',
    role: 'Roadmaps & milestones',
    color: 'rgb(var(--domain-tools))',
    badgeClass: 'bg-surface-200 text-text-secondary border-border',
    description: 'Breaks goals into milestones and concrete study or search plans.',
  },
];
