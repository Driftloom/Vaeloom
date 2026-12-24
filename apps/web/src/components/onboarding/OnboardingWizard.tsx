'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api } from '@/lib/api';
import { useToast } from '@/components/shared/Toast';
import { AUTHORITATIVE_CATALOG } from '@/lib/connectors-catalog';

interface OnboardingStep {
  id: string;
  title: string;
  description: string;
  required: boolean;
  weight: number;
}

interface OnboardingProgress {
  earnedPct: number;
  marketReady: boolean;
  totalWeight: number;
  completedWeight: number;
  requiredRemaining: string[];
  skippedSteps: string[];
}

interface ResumeScanCheck {
  id: string;
  label: string;
  passed: boolean;
}

interface ResumeScan {
  score: number;
  checks: ResumeScanCheck[];
  matchedKeywords: string[];
  wordCount: number;
}

interface OnboardingState {
  id: string;
  userId: string;
  workspaceId?: string;
  currentStep: string;
  completedSteps: string[];
  isCompleted: boolean;
  stepData: Record<string, unknown>;
  steps?: OnboardingStep[];
  progress?: OnboardingProgress;
}

/**
 * Last-resort copy so the wizard still renders against a backend that predates
 * the server-owned registry. The server's `steps` array always wins when present.
 */
const FALLBACK_STEPS: OnboardingStep[] = [
  {
    id: 'PROFILE',
    title: 'Profile',
    description: 'Tell us about yourself',
    required: true,
    weight: 25,
  },
  {
    id: 'WORKSPACE',
    title: 'Workspace',
    description: 'Name your workspace',
    required: true,
    weight: 20,
  },
  {
    id: 'RESUME',
    title: 'Resume & Skills',
    description: 'Add your background',
    required: true,
    weight: 35,
  },
  {
    id: 'CONNECTORS',
    title: 'Integrations',
    description: 'Pick tools to connect',
    required: false,
    weight: 20,
  },
];

const FALLBACK_PROGRESS: OnboardingProgress = {
  earnedPct: 0,
  marketReady: false,
  totalWeight: 100,
  completedWeight: 0,
  requiredRemaining: ['PROFILE', 'WORKSPACE', 'RESUME'],
  skippedSteps: [],
};

const PLANNED_CONNECTORS = AUTHORITATIVE_CATALOG.filter((connector) => connector.isTop).slice(0, 4);

export function OnboardingWizard() {
  const router = useRouter();
  const { toast } = useToast();

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [state, setState] = useState<OnboardingState | null>(null);

  const [displayName, setDisplayName] = useState('');
  const [jobTitle, setJobTitle] = useState('');
  const [workspaceName, setWorkspaceName] = useState('');
  const [skills, setSkills] = useState('');
  const [connectedTools, setConnectedTools] = useState<string[]>([]);
  const [uploadingResume, setUploadingResume] = useState(false);
  const [uploadedFileName, setUploadedFileName] = useState<string | null>(null);
  const [resumeScan, setResumeScan] = useState<ResumeScan | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const steps = useMemo<OnboardingStep[]>(
    () => (state?.steps && state.steps.length > 0 ? state.steps : FALLBACK_STEPS),
    [state],
  );
  const progress = state?.progress ?? FALLBACK_PROGRESS;

  const currentStepIndex = Math.max(
    0,
    steps.findIndex((step) => step.id === state?.currentStep),
  );
  const activeStep = steps[currentStepIndex] ?? steps[0];
  const isLastStep = currentStepIndex >= steps.length - 1;

  const navigateToWorkspace = useCallback(
    (workspaceId?: string) => {
      router.push(workspaceId ? `/workspace/${workspaceId}` : '/workspace');
    },
    [router],
  );

  const loadState = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const data = await api.request<OnboardingState>('/onboarding');
      if (data.isCompleted) {
        navigateToWorkspace(data.workspaceId);
        return;
      }
      setState(data);

      const stepData = data.stepData || {};
      if (typeof stepData['displayName'] === 'string') setDisplayName(stepData['displayName']);
      if (typeof stepData['jobTitle'] === 'string') setJobTitle(stepData['jobTitle']);
      if (typeof stepData['skills'] === 'string') setSkills(stepData['skills']);
      if (Array.isArray(stepData['connectedTools'])) {
        setConnectedTools(stepData['connectedTools'] as string[]);
      }

      // The workspace already exists (created at signup). Show its real name so
      // the rename field edits something rather than asking the user to retype
      // a default they have never seen. A failed lookup must not block setup.
      if (typeof stepData['workspaceName'] !== 'string') {
        const workspaces = await api.listWorkspaces().catch(() => []);
        const active = workspaces.find((workspace) => workspace.id === data.workspaceId);
        if (active?.name) setWorkspaceName(active.name);
      }
      const resume = stepData['resume'];
      if (resume && typeof resume === 'object' && 'filename' in resume) {
        setUploadedFileName(String((resume as { filename?: unknown }).filename ?? ''));
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Could not load your setup state';
      setLoadError(message);
    } finally {
      setLoading(false);
    }
  }, [navigateToWorkspace]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  const uploadResume = useCallback(
    async (file: File) => {
      setUploadingResume(true);
      try {
        const formData = new FormData();
        formData.append('file', file);

        const res = await api.request<{
          filename: string;
          extractedSkills: string[];
          skillsCount: number;
          scan: ResumeScan | null;
          state: OnboardingState;
        }>('/onboarding/resume', {
          method: 'POST',
          body: formData,
        });

        setUploadedFileName(res.filename);
        setResumeScan(res.scan ?? null);
        if (res.state) setState(res.state);

        if (res.extractedSkills && res.extractedSkills.length > 0) {
          setSkills((prev) => {
            const current = prev
              ? prev
                  .split(',')
                  .map((item) => item.trim())
                  .filter(Boolean)
              : [];
            return Array.from(new Set([...current, ...res.extractedSkills])).join(', ');
          });
        }

        toast({
          tone: 'success',
          title: 'Resume analyzed',
          detail:
            res.skillsCount > 0
              ? `Matched ${res.skillsCount} skills from ${res.filename}`
              : `Read ${res.filename}. Add your skills below to improve matching.`,
        });
      } catch (err) {
        toast({
          tone: 'error',
          title: 'Upload failed',
          detail: err instanceof Error ? err.message : 'Could not parse the resume file',
        });
      } finally {
        setUploadingResume(false);
      }
    },
    [toast],
  );

  const handleResumeFileUpload = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) void uploadResume(file);
    event.target.value = '';
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragActive(false);
    const file = event.dataTransfer.files?.[0];
    if (file) void uploadResume(file);
  };

  const stepPayload = (): Record<string, unknown> => {
    switch (activeStep?.id) {
      case 'PROFILE':
        return { displayName: displayName.trim(), jobTitle: jobTitle.trim() };
      case 'WORKSPACE':
        return { workspaceName: workspaceName.trim() };
      case 'RESUME':
        return { skills: skills.trim() };
      case 'CONNECTORS':
        return { connectedTools };
      default:
        return {};
    }
  };

  const handleNext = async () => {
    if (!state || submitting) return;
    setSubmitting(true);
    const payload = stepPayload();

    try {
      if (!isLastStep) {
        const res = await api.request<OnboardingState>('/onboarding/step', {
          method: 'POST',
          body: JSON.stringify({
            step: steps[currentStepIndex + 1]?.id ?? 'COMPLETED',
            step_data: payload,
            skip: false,
          }),
        });
        setState(res);
      } else {
        const res = await api.request<OnboardingState>('/onboarding/complete', {
          method: 'POST',
          body: JSON.stringify({ final_data: payload, skip: false }),
        });
        toast({
          tone: 'success',
          title: 'You are set up',
          detail: 'Your workspace is ready.',
        });
        navigateToWorkspace(res?.workspaceId || state.workspaceId);
      }
    } catch (err) {
      // The UI must never advance on a failed write: a wizard that walks
      // forward while the server rejected the step is a broken demo and a
      // broken product.
      toast({
        tone: 'error',
        title: 'Could not save this step',
        detail: err instanceof Error ? err.message : 'Please try again',
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleSkip = async () => {
    if (!state || submitting) return;
    setSubmitting(true);

    try {
      if (!isLastStep) {
        const res = await api.request<OnboardingState>('/onboarding/step', {
          method: 'POST',
          body: JSON.stringify({
            step: steps[currentStepIndex + 1]?.id ?? 'COMPLETED',
            step_data: {},
            skip: true,
          }),
        });
        setState(res);
      } else {
        // Deferring the optional final step must still close the enrollment,
        // otherwise the next sign-in routes straight back into onboarding.
        // `skip` is what keeps the deferral out of the completed set.
        const res = await api.request<OnboardingState>('/onboarding/complete', {
          method: 'POST',
          body: JSON.stringify({ final_data: {}, skip: true }),
        });
        navigateToWorkspace(res?.workspaceId || state.workspaceId);
      }
    } catch (err) {
      toast({
        tone: 'error',
        title: 'Could not defer this step',
        detail: err instanceof Error ? err.message : 'Please try again',
      });
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <div className="h-10 w-10 animate-spin rounded-full border-4 border-primary/30 border-t-primary" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="mx-auto max-w-md rounded-2xl border border-border bg-surface p-8 text-center shadow-xs">
        <h2 className="text-lg font-display font-medium text-text">Setup could not load</h2>
        <p role="alert" className="mt-2 text-sm text-error">
          {loadError}
        </p>
        <button
          type="button"
          onClick={() => void loadState()}
          className="mt-6 rounded-lg bg-action px-5 py-2 text-sm font-semibold text-action-fg hover:bg-action-hover"
        >
          Try again
        </button>
      </div>
    );
  }

  const skillList = skills
    ? skills
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
    : [];

  const stepTitleById = new Map(steps.map((step) => [step.id, step.title]));
  const requiredLeft = progress.requiredRemaining
    .map((id) => stepTitleById.get(id) ?? id)
    .join(', ');

  return (
    <div className="mx-auto max-w-2xl rounded-2xl border border-border bg-surface p-8 shadow-xs">
      {/* Progress is the server's number. The client only renders it. */}
      <div className="mb-6">
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium text-text-muted">Setup progress</span>
          <span className="font-semibold text-text" aria-live="polite">
            {progress.earnedPct}%
          </span>
        </div>
        <div
          className="mt-2 h-2 w-full overflow-hidden rounded-full bg-border"
          role="progressbar"
          aria-valuenow={progress.earnedPct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Setup progress"
        >
          <div
            className="h-full rounded-full bg-action transition-all duration-300"
            style={{ width: `${progress.earnedPct}%` }}
          />
        </div>
        {progress.marketReady ? (
          <p className="mt-2 inline-flex items-center gap-1.5 rounded-full bg-success/10 px-2 py-0.5 text-2xs font-medium text-success">
            Market-Ready — every required step is done
          </p>
        ) : (
          <p className="mt-2 text-2xs text-text-muted">
            Still required: {requiredLeft || 'nothing'}
          </p>
        )}
      </div>

      {/* Stepper Header */}
      <div className="mb-8">
        <div className="flex items-center justify-between">
          {steps.map((step, idx) => {
            const isComplete = state?.completedSteps?.includes(step.id) ?? false;
            const isSkipped = progress.skippedSteps.includes(step.id);
            return (
              <React.Fragment key={step.id}>
                <div className="flex flex-col items-center">
                  <div
                    className={`flex h-9 w-9 items-center justify-center rounded-full text-sm font-semibold transition-colors ${
                      idx === currentStepIndex
                        ? 'bg-action text-action-fg shadow-xs'
                        : isComplete
                          ? 'bg-success text-white'
                          : isSkipped
                            ? 'border border-border bg-surface-hover text-text-muted'
                            : 'border border-border bg-surface text-text-muted'
                    }`}
                  >
                    {isComplete ? '✓' : isSkipped ? '–' : idx + 1}
                  </div>
                  <span className="mt-2 text-xs font-medium text-text-muted">{step.title}</span>
                </div>
                {idx < steps.length - 1 && (
                  <div
                    className={`mx-3 h-0.5 flex-1 transition-colors ${
                      isComplete ? 'bg-success' : 'bg-border'
                    }`}
                  />
                )}
              </React.Fragment>
            );
          })}
        </div>
      </div>

      {/* Step Content */}
      <div className="mb-8">
        <h2 className="text-xl font-display font-medium text-text">{activeStep?.title}</h2>
        <p className="mt-1 text-sm text-text-muted">{activeStep?.description}</p>

        <div className="mt-6 space-y-4">
          {activeStep?.id === 'PROFILE' && (
            <>
              <div>
                <label
                  htmlFor="onboarding-display-name"
                  className="block text-sm font-medium text-text"
                >
                  Display Name
                </label>
                <input
                  id="onboarding-display-name"
                  type="text"
                  value={displayName}
                  onChange={(event) => setDisplayName(event.target.value)}
                  placeholder="e.g. Alex Doe"
                  maxLength={120}
                  className="mt-1 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text focus:border-action focus:outline-hidden"
                />
              </div>
              <div>
                <label
                  htmlFor="onboarding-job-title"
                  className="block text-sm font-medium text-text"
                >
                  Target Role / Job Title
                </label>
                <input
                  id="onboarding-job-title"
                  type="text"
                  value={jobTitle}
                  onChange={(event) => setJobTitle(event.target.value)}
                  placeholder="e.g. Staff Software Engineer"
                  maxLength={160}
                  className="mt-1 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text focus:border-action focus:outline-hidden"
                />
              </div>
            </>
          )}

          {activeStep?.id === 'WORKSPACE' && (
            <div>
              <label
                htmlFor="onboarding-workspace-name"
                className="block text-sm font-medium text-text"
              >
                Workspace Name
              </label>
              <input
                id="onboarding-workspace-name"
                type="text"
                value={workspaceName}
                onChange={(event) => setWorkspaceName(event.target.value)}
                placeholder="e.g. Engineering & Career"
                maxLength={120}
                className="mt-1 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text focus:border-action focus:outline-hidden"
              />
              <p className="mt-2 text-xs text-text-muted">
                Your workspace isolates your documents, agent workflows, and integration secrets.
                Leave this blank to keep the name generated at signup.
              </p>
            </div>
          )}

          {activeStep?.id === 'RESUME' && (
            <div className="space-y-4">
              <div>
                <span className="mb-1 block text-sm font-medium text-text">
                  Upload Resume (Optional)
                </span>
                <div
                  onDragOver={(event) => {
                    event.preventDefault();
                    setDragActive(true);
                  }}
                  onDragLeave={() => setDragActive(false)}
                  onDrop={handleDrop}
                  className={`relative rounded-lg border-2 border-dashed p-6 text-center transition-colors ${
                    dragActive
                      ? 'border-action bg-action/5'
                      : 'border-border bg-surface hover:border-action'
                  }`}
                >
                  <input
                    type="file"
                    accept=".pdf,.docx,.txt,.md"
                    onChange={handleResumeFileUpload}
                    disabled={uploadingResume}
                    aria-label="Upload resume"
                    className="absolute inset-0 h-full w-full cursor-pointer opacity-0 disabled:cursor-not-allowed"
                  />
                  <div className="flex flex-col items-center justify-center space-y-2">
                    <svg
                      className="h-8 w-8 text-text-muted"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth="2"
                        d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"
                      />
                    </svg>
                    {uploadingResume ? (
                      <p className="animate-pulse text-sm font-medium text-action">
                        Analyzing resume & extracting skills...
                      </p>
                    ) : uploadedFileName ? (
                      <div>
                        <p className="text-sm font-medium text-success">
                          ✓ Uploaded: {uploadedFileName}
                        </p>
                        <p className="mt-1 text-xs text-text-muted">
                          Drop another file to replace it
                        </p>
                      </div>
                    ) : (
                      <div>
                        <p className="text-sm font-medium text-text">
                          Drop a file here, or click to choose
                        </p>
                        <p className="mt-1 text-xs text-text-muted">
                          PDF, DOCX, TXT, or MD (max 10MB) — skills are extracted automatically
                        </p>
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {resumeScan && (
                <div className="rounded-xl border border-border bg-surface-hover/50 p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-text">
                      Resume scan
                    </span>
                    <span className="text-sm font-semibold text-text">{resumeScan.score}/100</span>
                  </div>
                  <ul className="mt-3 space-y-1.5">
                    {resumeScan.checks.map((check) => (
                      <li key={check.id} className="flex items-center gap-2 text-xs">
                        <span className={check.passed ? 'text-success' : 'text-text-muted'}>
                          {check.passed ? '✓' : '—'}
                        </span>
                        <span className={check.passed ? 'text-text' : 'text-text-muted'}>
                          {check.label}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <p className="mt-2 text-2xs text-text-muted">
                    {resumeScan.wordCount} words · {resumeScan.matchedKeywords.length} skills
                    matched
                  </p>
                </div>
              )}

              <div>
                <label htmlFor="onboarding-skills" className="block text-sm font-medium text-text">
                  Key Skills (comma separated)
                </label>
                <textarea
                  id="onboarding-skills"
                  value={skills}
                  onChange={(event) => setSkills(event.target.value)}
                  rows={3}
                  placeholder="Python, Next.js, Distributed Systems, Machine Learning..."
                  className="mt-1 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text focus:border-action focus:outline-hidden"
                />
                {skillList.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {skillList.map((skill) => (
                      <span
                        key={skill}
                        className="inline-flex items-center rounded bg-action/10 px-2 py-0.5 text-xs font-medium text-action"
                      >
                        {skill}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {activeStep?.id === 'CONNECTORS' && (
            <div className="space-y-4">
              <p className="text-xs text-text-muted">
                Pick the tools you plan to connect. Nothing is authorized from this screen — each
                connection is opened from Settings when you are ready.
              </p>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {PLANNED_CONNECTORS.map((connector) => {
                  const isChecked = connectedTools.includes(connector.id);
                  return (
                    <button
                      key={connector.id}
                      type="button"
                      aria-pressed={isChecked}
                      onClick={() => {
                        setConnectedTools((current) =>
                          current.includes(connector.id)
                            ? current.filter((id) => id !== connector.id)
                            : [...current, connector.id],
                        );
                      }}
                      className={`relative flex flex-col justify-between rounded-xl border p-4 text-left transition-all duration-150 ${
                        isChecked
                          ? 'border-action bg-action/5 shadow-xs'
                          : 'border-border bg-surface hover:border-text-muted/40 hover:bg-surface-hover'
                      }`}
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <span className="text-sm font-semibold text-text">{connector.name}</span>
                          <span
                            className={`mt-0.5 inline-flex h-4 w-4 items-center justify-center rounded border text-2xs ${
                              isChecked
                                ? 'border-action bg-action text-action-fg'
                                : 'border-border text-transparent'
                            }`}
                            aria-hidden
                          >
                            ✓
                          </span>
                        </div>
                        <p className="mt-2 line-clamp-2 text-xs text-text-muted">
                          {connector.description}
                        </p>
                      </div>
                      <div className="mt-3 flex items-center gap-1.5">
                        <span className="inline-block rounded bg-surface-200 px-1.5 py-0.5 text-2xs font-medium text-text-muted">
                          {connector.category}
                        </span>
                        <span className="text-2xs text-text-muted">
                          {isChecked ? 'Planned' : 'Optional'}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>

              <div className="mt-6 rounded-xl border border-border/80 bg-surface-hover/50 p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-text">
                    Summary
                  </span>
                  <span className="text-xs text-text-muted">
                    {connectedTools.length}{' '}
                    {connectedTools.length === 1 ? 'connector' : 'connectors'} planned
                  </span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
                  <div>
                    <span className="text-text-muted">Member: </span>
                    <span className="font-medium text-text">
                      {displayName || 'Anonymous Member'}
                    </span>
                  </div>
                  <div>
                    <span className="text-text-muted">Target: </span>
                    <span className="font-medium text-text">{jobTitle || 'General Career'}</span>
                  </div>
                  <div>
                    <span className="text-text-muted">Workspace: </span>
                    <span className="font-medium text-text">
                      {workspaceName || 'Default Workspace'}
                    </span>
                  </div>
                  <div>
                    <span className="text-text-muted">Skills: </span>
                    <span className="font-medium text-text">{skillList.length} indexed</span>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Navigation Controls */}
      <div className="flex items-center justify-between border-t border-border pt-6">
        {activeStep?.required ? (
          // A required step is what Market-Ready is defined by. Letting the
          // user defer it, then closing the enrollment, would strand them one
          // step short with no way back in - so the honest affordance is to
          // say it is required rather than offer a skip that cannot be undone.
          <span className="text-xs text-text-muted">Required to reach Market-Ready</span>
        ) : (
          <button
            type="button"
            onClick={() => void handleSkip()}
            disabled={submitting}
            className="text-sm font-medium text-text-muted hover:text-text disabled:opacity-50"
          >
            Not now
          </button>
        )}
        <button
          type="button"
          onClick={() => void handleNext()}
          disabled={
            submitting || uploadingResume || (activeStep?.id === 'PROFILE' && !displayName.trim())
          }
          className="rounded-lg bg-action px-6 py-2 text-sm font-semibold text-action-fg shadow-xs transition-all hover:bg-action-hover disabled:opacity-50"
        >
          {submitting ? 'Saving...' : isLastStep ? 'Complete & Launch' : 'Continue'}
        </button>
      </div>
    </div>
  );
}
