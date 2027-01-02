import { notFound, redirect } from 'next/navigation';

export default async function ChatTabRedirectPage({
  params,
}: {
  params: Promise<{ workspaceId: string; tab: string }>;
}) {
  const { workspaceId, tab } = await params;
  if (tab === 'memory') {
    redirect(`/workspace/${workspaceId}/memory`);
  }
  if (tab === 'squads') {
    redirect(`/workspace/${workspaceId}/chat?squad=open`);
  }
  if (tab === 'models') {
    redirect(`/workspace/${workspaceId}/chat?models=open`);
  }
  notFound();
}
