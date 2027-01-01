import Link from 'next/link';

export default function WorkspaceNotFound() {
  return (
    <div className="flex h-full flex-col items-center justify-center min-h-[60dvh] px-4 py-12">
      <div className="w-full max-w-md rounded-xl border border-border bg-surface p-6 text-center space-y-4">
        <p className="font-mono text-sm text-text-muted tabular-nums">404</p>
        <div className="space-y-1.5">
          <h1 className="text-xl font-sans font-semibold text-text tracking-tight">
            Workspace not found
          </h1>
          <p className="text-sm leading-relaxed text-text-muted">
            This workspace does not exist or you do not have access to it.
          </p>
        </div>
        <div className="flex flex-wrap items-center justify-center gap-2 pt-2">
          <Link href="/workspace" className="btn-primary">
            Open workspace
          </Link>
          <Link href="/" className="btn-secondary">
            Go home
          </Link>
        </div>
      </div>
    </div>
  );
}
