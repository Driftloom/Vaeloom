'use client';

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { Toast as UiKitToast } from '@vaeloom/ui-kit';

type ToastTone = 'success' | 'error' | 'info' | 'warning';

interface ToastItem {
  id: string;
  tone: ToastTone;
  title: string;
  detail?: string;
  durationMs: number;
}

interface ToastContextValue {
  toast: (t: Omit<ToastItem, 'id' | 'durationMs'> & { durationMs?: number }) => void;
}

const ToastContext = createContext<ToastContextValue>({ toast: () => {} });

export function useToast() {
  return useContext(ToastContext);
}

/**
 * Reading-time dwell floor: `max(4s, wordCount * 400ms + 2s)` so longer
 * messages stay visible long enough to read without rushing the user.
 */
export function computeToastDwellMs(title: string, detail?: string): number {
  const words = `${title} ${detail ?? ''}`.trim().split(/\s+/).filter(Boolean).length;
  return Math.max(4000, words * 400 + 2000);
}

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const counter = useRef(0);
  const timersRef = useRef<Map<string, number>>(new Map());
  const durationsRef = useRef<Map<string, number>>(new Map());

  const dismiss = useCallback((id: string) => {
    const timerId = timersRef.current.get(id);
    if (timerId) {
      window.clearTimeout(timerId);
      timersRef.current.delete(id);
    }
    durationsRef.current.delete(id);
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pauseTimer = useCallback((id: string) => {
    const timerId = timersRef.current.get(id);
    if (timerId) {
      window.clearTimeout(timerId);
      timersRef.current.delete(id);
    }
  }, []);

  const resumeTimer = useCallback(
    (id: string) => {
      const duration = durationsRef.current.get(id) ?? 4000;
      const timerId = window.setTimeout(() => dismiss(id), duration);
      timersRef.current.set(id, timerId);
    },
    [dismiss],
  );

  const toast = useCallback(
    (t: Omit<ToastItem, 'id' | 'durationMs'> & { durationMs?: number }) => {
      const id = `toast-${++counter.current}`;
      const durationMs = t.durationMs ?? computeToastDwellMs(t.title, t.detail);
      durationsRef.current.set(id, durationMs);
      setToasts((prev) => [...prev, { ...t, id, durationMs }]);
      const timerId = window.setTimeout(() => dismiss(id), durationMs);
      timersRef.current.set(id, timerId);
    },
    [dismiss],
  );

  const value = useMemo(() => ({ toast }), [toast]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setToasts((prev) => {
          if (prev.length === 0) return prev;
          const last = prev[prev.length - 1]!;
          const timerId = timersRef.current.get(last.id);
          if (timerId) {
            window.clearTimeout(timerId);
            timersRef.current.delete(last.id);
          }
          durationsRef.current.delete(last.id);
          return prev.slice(0, -1);
        });
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, []);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        className="fixed bottom-4 right-4 left-4 sm:left-auto z-[90] flex sm:w-full sm:max-w-sm flex-col gap-2 pointer-events-none"
        role="region"
        aria-label="Notifications"
        aria-live="polite"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            className="toast-enter pointer-events-auto"
            onMouseEnter={() => pauseTimer(t.id)}
            onMouseLeave={() => resumeTimer(t.id)}
          >
            <UiKitToast
              id={t.id}
              type={t.tone}
              title={t.detail ? t.title : undefined}
              message={t.detail ?? t.title}
              onDismiss={dismiss}
            />
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
