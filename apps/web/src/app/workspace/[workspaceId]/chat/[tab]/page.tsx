import { notFound, redirect } from 'next/navigation';

const VALID_CHAT_TABS = new Set(['squads', 'models', 'memory']);

export default async function ChatTabRedirectPage({
  params,
}: {
  params: Promise<{ workspaceId: string; tab: string }>;
}) {
  const { workspaceId, tab } = await params;
  if (!VALID_CHAT_TABS.has(tab)) {
    notFound();
  }
  redirect(`/workspace/${encodeURIComponent(workspaceId)}/chat?tab=${encodeURIComponent(tab)}`);
}
