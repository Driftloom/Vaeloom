import { LoadingSpinner } from '@/components/common/LoadingSpinner';

export default function RootLoading() {
  return (
    <div
      className="min-h-screen flex items-center justify-center bg-background px-4"
      role="status"
      aria-live="polite"
    >
      <LoadingSpinner size="md" text="Loading…" />
    </div>
  );
}
