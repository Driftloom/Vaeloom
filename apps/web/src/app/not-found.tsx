import Link from 'next/link';

export default function NotFound() {
  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-background px-4 py-12">
      <div className="w-full max-w-md rounded-xl border border-border bg-surface p-6 text-center space-y-4">
        <p className="font-mono text-sm text-text-muted tabular-nums">404</p>
        <div className="space-y-1.5">
          <h1 className="text-xl font-sans font-semibold text-text tracking-tight">
            Page not found
          </h1>
          <p className="text-sm leading-relaxed text-text-muted">
            The page you requested does not exist or has moved.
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
