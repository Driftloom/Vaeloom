/**
 * Canonical Vaeloom Route Manifest
 *
 * Single source of truth for:
 * - Navigation links in Sidebar, TopNav, and CommandCenter
 * - Breadcrumb resolution
 * - DataMode categorization (live vs preview vs stub)
 * - Enterprise capability gating
 * - Automated E2E route coverage and accessibility scanning
 */

export type DataMode = 'live' | 'preview' | 'stub' | 'dead';
export type NavSection =
  'Assist' | 'Memory' | 'Career' | 'Operations' | 'Trust & Rights' | 'Enterprise';

export type AppPortalMode = 'workspace' | 'admin' | 'developer';

export type DomainAccent =
  'ops' | 'chat' | 'agents' | 'tools' | 'memory' | 'docs' | 'career' | 'system';

export interface PortalModeConfig {
  id: AppPortalMode;
  label: string;
  shortLabel: string;
  badge: string;
  description: string;
  defaultSubpath: string;
}

export const PORTAL_MODES: Record<AppPortalMode, PortalModeConfig> = {
  workspace: {
    id: 'workspace',
    label: 'Personal Workspace',
    shortLabel: 'Workspace',
    badge: 'User App',
    description: 'Autonomous copilot, memory graph, career strategy, and personal tools.',
    defaultSubpath: '',
  },
  admin: {
    id: 'admin',
    label: 'Admin Console',
    shortLabel: 'Admin',
    badge: 'Governance',
    description: 'Organization management, billing, compliance audit, and enterprise security.',
    defaultSubpath: 'admin',
  },
  developer: {
    id: 'developer',
    label: 'Developer Studio',
    shortLabel: 'Developer',
    badge: 'AI Systems',
    description: 'Cognitive engine (S1/S2), Agent Council, MCP connectors, and API consoles.',
    defaultSubpath: 'developer',
  },
};

export interface RouteDefinition {
  id: string;
  /** Subroute relative to /workspace/[workspaceId] (empty string represents the workspace root/dashboard) */
  subpath: string;
  label: string;
  section: NavSection;
  domain?: DomainAccent;
  dataMode: DataMode;
  enterprise?: boolean;
  breadcrumbTitle: string;
  aliases?: string[];
  redirectTo?: string;
  primaryAction?: string;
  mobilePattern?: 'single-column' | 'list-to-detail' | 'drawer';
  description?: string;
}

export const WORKSPACE_ROUTES: readonly RouteDefinition[] = [
  // ── Assist ─────────────────────────────────────────────────────────────
  {
    id: 'dashboard',
    subpath: '',
    label: 'Dashboard',
    section: 'Assist',
    domain: 'ops',
    dataMode: 'live',
    breadcrumbTitle: 'Dashboard',
    primaryAction: 'Start Next Action',
    mobilePattern: 'single-column',
    description: 'Overview of activity, deadlines, and pending approvals.',
  },
  {
    id: 'capabilities',
    subpath: 'capabilities',
    label: 'Capabilities',
    section: 'Assist',
    domain: 'tools',
    dataMode: 'live',
    breadcrumbTitle: 'Capabilities',
    primaryAction: 'Configure Capability',
    mobilePattern: 'drawer',
    description: 'Manage agents, skills, tools, plugins, and connectors.',
  },
  {
    id: 'capability-skill',
    subpath: 'capabilities/skills/[skillId]',
    label: 'Skill Detail',
    section: 'Assist',
    domain: 'tools',
    dataMode: 'live',
    breadcrumbTitle: 'Skill Detail',
    primaryAction: 'Open Playground',
    mobilePattern: 'single-column',
    description: 'Skill contract, telemetry, and test playground.',
  },
  {
    id: 'chat',
    subpath: 'chat',
    label: 'Chat',
    section: 'Assist',
    domain: 'chat',
    dataMode: 'live',
    breadcrumbTitle: 'Chat',
    primaryAction: 'Send Message',
    mobilePattern: 'single-column',
    description: 'Ask questions grounded in your files and memory.',
  },
  {
    id: 'agents',
    subpath: 'agents',
    label: 'Agents',
    section: 'Assist',
    domain: 'agents',
    dataMode: 'live',
    breadcrumbTitle: 'Agents',
    primaryAction: 'Deploy Agent',
    mobilePattern: 'list-to-detail',
    description: 'Specialist agent status, configuration, and logs.',
  },
  {
    id: 'cognition',
    subpath: 'cognition',
    label: 'Cognitive Engine',
    section: 'Assist',
    domain: 'agents',
    dataMode: 'live',
    breadcrumbTitle: 'Cognitive Engine',
    description: 'Routing diagnostics and briefing status.',
  },
  {
    id: 'council',
    subpath: 'council',
    label: 'Agent Council',
    section: 'Assist',
    domain: 'agents',
    dataMode: 'preview',
    breadcrumbTitle: 'Agent Council',
    description: 'Experimental multi-agent review simulation.',
  },

  // ── Memory ────────────────────────────────────────────────────────────
  {
    id: 'memory',
    subpath: 'memory',
    label: 'Memory',
    section: 'Memory',
    domain: 'memory',
    dataMode: 'live',
    breadcrumbTitle: 'Memory',
    primaryAction: 'Explore Knowledge Node',
    mobilePattern: 'drawer',
    description: 'Saved notes, extracted facts, and memory history.',
  },
  {
    id: 'vault-sync',
    subpath: 'memory/vault',
    label: 'Vault Sync',
    section: 'Memory',
    domain: 'memory',
    dataMode: 'live',
    breadcrumbTitle: 'Vault Sync',
    primaryAction: 'Request Sync',
    mobilePattern: 'single-column',
    description: 'Markdown vault sync status and conflict resolution.',
  },
  // These three existed as pages but were absent from the manifest, so they
  // were reachable only from the quick-nav cards inside /memory — no sidebar
  // entry, no breadcrumb, and no command-palette result.
  {
    id: 'memory-graph',
    subpath: 'memory/graph',
    label: 'Knowledge Graph',
    section: 'Memory',
    domain: 'memory',
    dataMode: 'live',
    breadcrumbTitle: 'Knowledge Graph',
    primaryAction: 'Explore Knowledge Node',
    mobilePattern: 'single-column',
    description: 'Explore connections across people, skills, and documents.',
  },
  {
    id: 'memory-scale',
    subpath: 'memory/scale',
    label: 'Memory Rollups',
    section: 'Memory',
    domain: 'memory',
    dataMode: 'live',
    breadcrumbTitle: 'Memory Rollups',
    primaryAction: 'Explore Knowledge Node',
    mobilePattern: 'single-column',
    description: 'Daily, weekly, monthly, and annual memory summaries.',
  },
  {
    id: 'memory-corrections',
    subpath: 'memory/corrections',
    label: 'Corrections',
    section: 'Memory',
    domain: 'memory',
    dataMode: 'live',
    breadcrumbTitle: 'Corrections',
    primaryAction: 'Explore Knowledge Node',
    mobilePattern: 'single-column',
    description: 'Review and supersede outdated or incorrect memories.',
  },
  {
    id: 'search',
    subpath: 'search',
    label: 'Search',
    section: 'Memory',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Search',
    primaryAction: 'Execute Search',
    mobilePattern: 'single-column',
    description: 'Search across documents, memories, jobs, and tasks.',
  },
  {
    id: 'files',
    subpath: 'documents',
    label: 'Documents',
    section: 'Memory',
    domain: 'docs',
    dataMode: 'live',
    breadcrumbTitle: 'Documents',
    aliases: ['files'],
    primaryAction: 'Upload Document',
    mobilePattern: 'list-to-detail',
    description: 'Upload, organize, preview, and version workspace files.',
  },

  // ── Career ────────────────────────────────────────────────────────────
  {
    id: 'career',
    subpath: 'career',
    label: 'Career Strategy',
    section: 'Career',
    domain: 'career',
    dataMode: 'preview',
    breadcrumbTitle: 'Career Strategy',
    description: 'Target roles, skill gaps, and milestone planning.',
  },
  {
    id: 'resume',
    subpath: 'resume',
    label: 'Resumes',
    section: 'Career',
    domain: 'career',
    dataMode: 'live',
    breadcrumbTitle: 'Resumes',
    aliases: ['resumes'],
    primaryAction: 'Create Resume',
    mobilePattern: 'list-to-detail',
    description: 'Edit your master resume, tailor variants, and export PDF/DOCX.',
  },
  {
    id: 'jobs',
    subpath: 'jobs',
    label: 'Jobs',
    section: 'Career',
    domain: 'career',
    dataMode: 'live',
    breadcrumbTitle: 'Jobs',
    primaryAction: 'Find Opportunities',
    mobilePattern: 'list-to-detail',
    description: 'Search roles, compare fit, and save target openings.',
  },
  {
    id: 'applications',
    subpath: 'applications',
    label: 'Applications',
    section: 'Career',
    domain: 'career',
    dataMode: 'live',
    breadcrumbTitle: 'Applications',
    primaryAction: 'Submit Application',
    mobilePattern: 'list-to-detail',
    description: 'Track application stages and status updates.',
  },

  // ── Operations ────────────────────────────────────────────────────────
  {
    id: 'tasks',
    subpath: 'tasks',
    label: 'Tasks & Jobs',
    section: 'Operations',
    domain: 'ops',
    dataMode: 'preview',
    breadcrumbTitle: 'Tasks & Jobs',
    primaryAction: 'Trigger Task',
    mobilePattern: 'single-column',
    description: 'Background jobs, execution history, and task status.',
  },
  {
    id: 'history',
    subpath: 'history',
    label: 'Activity Log',
    section: 'Operations',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Activity Log',
    description: 'Record of document edits, agent runs, and actions.',
  },
  {
    id: 'schedule',
    subpath: 'schedule',
    label: 'Schedule',
    section: 'Operations',
    domain: 'ops',
    dataMode: 'live',
    breadcrumbTitle: 'Schedule',
    description: 'Calendar events, deadlines, and recurring jobs.',
  },
  {
    id: 'approvals',
    subpath: 'approvals',
    label: 'Approvals',
    section: 'Operations',
    domain: 'ops',
    dataMode: 'live',
    breadcrumbTitle: 'Approvals',
    primaryAction: 'Review Approval',
    mobilePattern: 'single-column',
    description: 'Approve or reject suggested agent actions.',
  },
  {
    id: 'connectors',
    subpath: 'connectors',
    label: 'Connectors',
    section: 'Operations',
    domain: 'tools',
    dataMode: 'live',
    breadcrumbTitle: 'Connectors',
    primaryAction: 'Add Connector',
    mobilePattern: 'list-to-detail',
    description: 'Connect MCP servers and external accounts.',
  },
  {
    id: 'email',
    subpath: 'email',
    label: 'Email',
    section: 'Operations',
    domain: 'tools',
    dataMode: 'preview',
    breadcrumbTitle: 'Email',
    description: 'Email triage, deadline extraction, and draft replies.',
  },
  // Existed as a page but was absent from the manifest: no sidebar entry,
  // no breadcrumb, no command-palette result (orphaned route).
  {
    id: 'notifications',
    subpath: 'notifications',
    label: 'Notifications',
    section: 'Operations',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Notifications',
    mobilePattern: 'single-column',
    description: 'Notification history, delivery status, and pending alerts.',
  },

  // ── Trust & Rights ────────────────────────────────────────────────────
  {
    id: 'profile',
    subpath: 'profile',
    label: 'Profile',
    section: 'Trust & Rights',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Profile',
    primaryAction: 'Edit Profile',
    description: 'Career profile, preferences, and account details.',
  },
  {
    id: 'settings',
    subpath: 'settings',
    label: 'Settings',
    section: 'Trust & Rights',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Workspace Settings',
    description: 'Workspace details, provider keys, theme, and privacy.',
  },
  {
    id: 'security',
    subpath: 'settings/security',
    label: 'Security',
    section: 'Trust & Rights',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Security',
    primaryAction: 'Manage 2FA',
    description: 'Two-factor authentication and active device sessions.',
  },
  {
    id: 'vault',
    subpath: 'vault',
    label: 'Credentials',
    section: 'Trust & Rights',
    domain: 'system',
    dataMode: 'live',
    breadcrumbTitle: 'Credentials',
    primaryAction: 'Store Secret',
    description: 'Encrypted credentials and identity verification tools.',
  },
  {
    id: 'help',
    subpath: 'help',
    label: 'Help',
    section: 'Trust & Rights',
    domain: 'system',
    dataMode: 'preview',
    breadcrumbTitle: 'Help',
    description: 'Guides, keyboard shortcuts, and troubleshooting.',
  },

  // ── Enterprise ────────────────────────────────────────────────────────
  {
    id: 'billing',
    subpath: 'billing',
    label: 'Billing & Plans',
    section: 'Enterprise',
    domain: 'system',
    enterprise: true,
    dataMode: 'live',
    breadcrumbTitle: 'Billing & Plans',
    description: 'Subscription plans, usage quotas, and invoices.',
  },
  {
    id: 'admin',
    subpath: 'admin',
    label: 'Admin',
    section: 'Enterprise',
    domain: 'system',
    enterprise: true,
    dataMode: 'live',
    breadcrumbTitle: 'Admin Console',
    description: 'Tenant users, service health, and audit logs.',
  },
  {
    id: 'organizations',
    subpath: 'organizations',
    label: 'Organizations',
    section: 'Enterprise',
    domain: 'system',
    enterprise: true,
    dataMode: 'live',
    breadcrumbTitle: 'Organizations',
    primaryAction: 'Add Organization Unit',
    mobilePattern: 'list-to-detail',
    description: 'Organization units, members, and invitations.',
  },
  {
    id: 'marketplace',
    subpath: 'marketplace',
    label: 'Marketplace',
    section: 'Enterprise',
    domain: 'tools',
    enterprise: true,
    dataMode: 'live',
    breadcrumbTitle: 'Marketplace',
    primaryAction: 'Install Extension',
    mobilePattern: 'list-to-detail',
    description: 'Browse and install plugins, connectors, and agents.',
  },
  {
    id: 'developer',
    subpath: 'developer',
    label: 'Developer',
    section: 'Enterprise',
    domain: 'system',
    enterprise: true,
    dataMode: 'live',
    breadcrumbTitle: 'Developer Console',
    primaryAction: 'Create API Key',
    description: 'API keys, webhooks, docs, and delivery logs.',
  },
  {
    id: 'feature-flags',
    subpath: 'feature-flags',
    label: 'Feature Flags',
    section: 'Enterprise',
    domain: 'system',
    enterprise: true,
    dataMode: 'live',
    breadcrumbTitle: 'Feature Flags',
    description: 'Rollout controls and feature switches.',
  },
] as const;

/**
 * True when a subpath declares a dynamic `[param]` segment. Dynamic routes are
 * resolvable (breadcrumbs, data-mode) but not directly navigable: static link
 * surfaces — sidebar fallback, command palette, help guides, e2e sweeps — must
 * skip them rather than build a literal bracket URL that lands on not-found.
 */
export function hasDynamicSegments(subpath: string): boolean {
  return /\[[^\]]+\]/.test(subpath);
}

/**
 * True when a concrete subroute matches a manifest subpath pattern, treating a
 * `[param]` pattern segment as a single-segment wildcard. Equivalent to strict
 * equality for bracket-free patterns.
 */
function matchesSubpath(pattern: string, subroute: string): boolean {
  const patternParts = pattern.split('/');
  const subParts = subroute.split('/');
  if (patternParts.length !== subParts.length) return false;
  return patternParts.every((segment, index) => {
    const candidate = subParts[index] ?? '';
    return segment.startsWith('[') && segment.endsWith(']')
      ? candidate.length > 0
      : segment === candidate;
  });
}

/**
 * Resolve breadcrumbs from the current browser pathname.
 */
export function resolveBreadcrumb(pathname: string): { section: string; title: string } {
  const parts = pathname.split('/').filter(Boolean);
  if (parts[0] !== 'workspace' || !parts[1]) {
    return { section: 'Vaeloom', title: 'Home' };
  }

  const subroute = parts.slice(2).join('/');

  // Exact match, including dynamic patterns (capabilities/skills/[skillId])
  const exact = WORKSPACE_ROUTES.find(
    (r) =>
      r.subpath === subroute ||
      r.aliases?.includes(subroute) ||
      matchesSubpath(r.subpath, subroute),
  );
  if (exact) {
    return { section: exact.section, title: exact.breadcrumbTitle };
  }

  // Prefix match (for detail routes like files/[id] or memory/[id])
  const baseSub = parts[2] || '';
  const baseMatch = WORKSPACE_ROUTES.find(
    (r) => r.subpath === baseSub || r.aliases?.includes(baseSub),
  );
  if (baseMatch) {
    return { section: baseMatch.section, title: baseMatch.breadcrumbTitle };
  }

  return {
    section: 'Workspace',
    title: subroute ? subroute.charAt(0).toUpperCase() + subroute.slice(1) : 'Overview',
  };
}

/**
 * Resolve the route definition for a given pathname.
 */
export function resolveRoute(pathname: string): RouteDefinition | undefined {
  const parts = pathname.split('/').filter(Boolean);
  if (parts[0] !== 'workspace' || !parts[1]) {
    return undefined;
  }
  const subroute = parts.slice(2).join('/');
  const exact = WORKSPACE_ROUTES.find(
    (r) =>
      r.subpath === subroute ||
      r.aliases?.includes(subroute) ||
      matchesSubpath(r.subpath, subroute),
  );
  if (exact) return exact;

  const baseSub = parts[2] || '';
  return WORKSPACE_ROUTES.find((r) => r.subpath === baseSub || r.aliases?.includes(baseSub));
}

export interface NavigationGroupLink {
  id: string;
  name: string;
  path: string;
  dataMode: DataMode;
  domain?: DomainAccent;
}

export interface NavigationGroup {
  label: string;
  enterprise?: boolean;
  links: NavigationGroupLink[];
}

export interface NavigationOptions {
  enableEnterprise?: boolean;
  portalMode?: AppPortalMode | 'all';
}

function buildLinks(routeIds: readonly string[], workspaceId: string): NavigationGroupLink[] {
  return routeIds
    .map((id) => WORKSPACE_ROUTES.find((r) => r.id === id))
    .filter((r): r is RouteDefinition => Boolean(r))
    .map((r) => ({
      id: r.id,
      name: r.label,
      path: r.subpath ? `/workspace/${workspaceId}/${r.subpath}` : `/workspace/${workspaceId}`,
      dataMode: r.dataMode,
      domain: r.domain,
    }));
}

/**
 * Returns accessible workspace navigation routes grouped by section,
 * optionally filtered to a specific AppPortalMode ('workspace', 'admin', 'developer').
 */
export function getNavigationGroups(
  workspaceId: string,
  options?: NavigationOptions,
): NavigationGroup[] {
  const portalMode = options?.portalMode;
  const enableEnterprise = options?.enableEnterprise ?? false;

  if (portalMode === 'workspace') {
    const groups: NavigationGroup[] = [
      {
        label: 'Assist',
        links: buildLinks(
          ['dashboard', 'chat', 'agents', 'capabilities', 'approvals'],
          workspaceId,
        ),
      },
      {
        label: 'Memory',
        links: buildLinks(['memory', 'vault-sync', 'search', 'files'], workspaceId),
      },
      {
        label: 'Career',
        links: buildLinks(['career', 'resume', 'jobs', 'applications'], workspaceId),
      },
      {
        label: 'Operations',
        links: buildLinks(['tasks', 'history', 'schedule', 'email', 'notifications'], workspaceId),
      },
      {
        label: 'Trust & Rights',
        links: buildLinks(['profile', 'settings', 'security', 'help'], workspaceId),
      },
    ];

    return groups;
  }

  if (portalMode === 'admin') {
    return [
      {
        label: 'Governance',
        enterprise: true,
        links: buildLinks(['admin', 'organizations', 'history', 'approvals'], workspaceId),
      },
      {
        label: 'Security & Access',
        enterprise: true,
        links: buildLinks(['settings', 'security', 'vault'], workspaceId),
      },
      {
        label: 'Billing & Operations',
        enterprise: true,
        links: buildLinks(['billing', 'feature-flags'], workspaceId),
      },
    ];
  }

  if (portalMode === 'developer') {
    const groups: NavigationGroup[] = [
      {
        label: 'AI Systems',
        links: buildLinks(['chat', 'cognition', 'capabilities', 'tasks'], workspaceId),
      },
      {
        label: 'Integrations & MCP',
        links: buildLinks(['connectors', 'marketplace', 'schedule'], workspaceId),
      },
      {
        label: 'Labs & Previews',
        links: buildLinks(['council'], workspaceId),
      },
    ];
    if (enableEnterprise) {
      groups.push({
        label: 'Developer Platform',
        enterprise: true,
        links: buildLinks(['developer', 'vault'], workspaceId),
      });
    } else {
      groups.push({
        label: 'Security & Credentials',
        links: buildLinks(['vault'], workspaceId),
      });
    }
    return groups;
  }

  // Fallback: all sections (for legacy or unfiltered view)
  const sections: NavSection[] = ['Assist', 'Memory', 'Career', 'Operations', 'Trust & Rights'];

  if (enableEnterprise) {
    sections.push('Enterprise');
  }

  return sections.map((sec) => {
    const routes = WORKSPACE_ROUTES.filter((r) => {
      if (r.section !== sec) return false;
      if (r.enterprise && !enableEnterprise) return false;
      // Dynamic detail routes have no literal URL to link to.
      if (hasDynamicSegments(r.subpath)) return false;
      return true;
    });

    return {
      label: sec,
      enterprise: sec === 'Enterprise',
      links: routes.map((r) => ({
        id: r.id,
        name: r.label,
        path: r.subpath ? `/workspace/${workspaceId}/${r.subpath}` : `/workspace/${workspaceId}`,
        dataMode: r.dataMode,
        domain: r.domain,
      })),
    };
  });
}
