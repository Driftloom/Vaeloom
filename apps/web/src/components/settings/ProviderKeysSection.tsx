'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { providerKeysApi, type ProviderKeyResponse } from '@/lib/api-client';
import { useToast } from '@/components/shared/Toast';
import { ConfirmDialog } from '@/components/shared/ConfirmDialog';
import {
  Button,
  Badge,
  IconButton,
  KeyIcon,
  CheckIcon,
  TrashIcon,
  RefreshCwIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  AlertCircleIcon,
  ShieldIcon,
  PlayIcon,
  PauseIcon,
} from '@vaeloom/ui-kit';

interface ProviderDef {
  id: string;
  label: string;
  hint: string;
  placeholder: string;
  requiresBaseUrl?: boolean;
  showBaseUrl?: boolean;
  baseUrlPlaceholder?: string;
  supportsCustomModels?: boolean;
}

const PROVIDERS: readonly ProviderDef[] = [
  {
    id: 'openai',
    label: 'OpenAI',
    hint: 'sk-... (GPT-4o, o3-mini, embeddings)',
    placeholder: 'sk-proj-... or sk-...',
  },
  {
    id: 'anthropic',
    label: 'Anthropic',
    hint: 'sk-ant-... (Claude 3.5 / 3.7 Sonnet)',
    placeholder: 'sk-ant-...',
  },
  {
    id: 'google',
    label: 'Google Gemini',
    hint: 'AI Studio / Gemini 2.5 Pro',
    placeholder: 'AIza...',
  },
  {
    id: 'openrouter',
    label: 'OpenRouter',
    hint: 'sk-or-... (multi-model routing & custom model IDs)',
    placeholder: 'sk-or-v1-...',
    supportsCustomModels: true,
  },
  {
    id: 'groq',
    label: 'Groq',
    hint: 'gsk_... (low-latency inference)',
    placeholder: 'gsk_...',
  },
  {
    id: 'mistral',
    label: 'Mistral AI',
    hint: 'Mistral Large & Codestral API',
    placeholder: '...',
  },
  {
    id: 'ollama',
    label: 'Ollama / Local',
    hint: 'Optional API key and host URL (e.g. Ollama Cloud or local)',
    placeholder: 'Optional for local Ollama',
    showBaseUrl: true,
    baseUrlPlaceholder: 'http://localhost:11434/v1',
    supportsCustomModels: true,
  },
  {
    id: 'custom',
    label: 'Custom OpenAI-compatible',
    hint: 'Any /v1/chat/completions endpoint (Astra, vLLM, LiteLLM)',
    placeholder: 'API key for your endpoint',
    requiresBaseUrl: true,
    showBaseUrl: true,
    baseUrlPlaceholder: 'https://api.example.com/v1',
    supportsCustomModels: true,
  },
];

type ProviderId = string;

function maskHint(key: ProviderKeyResponse) {
  return key.keyHint || `${key.keyPrefix}••••••••`;
}

function parseCustomModels(raw: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of raw.split(',')) {
    const clean = part.trim();
    if (!clean || seen.has(clean)) continue;
    seen.add(clean);
    out.push(clean);
  }
  return out;
}

export function ProviderKeysSection({
  workspaceId,
  initialProvider,
}: {
  workspaceId?: string;
  initialProvider?: string;
}) {
  const [keys, setKeys] = useState<ProviderKeyResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);
  const [validating, setValidating] = useState<string | null>(null);
  const [selectedProvider, setSelectedProvider] = useState<ProviderId>(() =>
    initialProvider && PROVIDERS.some((p) => p.id === initialProvider) ? initialProvider : 'openai',
  );

  useEffect(() => {
    if (initialProvider && PROVIDERS.some((p) => p.id === initialProvider)) {
      setSelectedProvider(initialProvider);
    }
  }, [initialProvider]);
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [baseUrlInput, setBaseUrlInput] = useState('');
  const [customModelsInput, setCustomModelsInput] = useState('');
  const [scope, setScope] = useState<'user' | 'workspace'>('user');
  const [showKey, setShowKey] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<ProviderKeyResponse | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editBaseUrl, setEditBaseUrl] = useState('');
  const [editCustomModels, setEditCustomModels] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);
  const { toast } = useToast();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await providerKeysApi.list({ workspace_id: workspaceId });
      setKeys(res.keys ?? []);
    } catch {
      setKeys([]);
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const providerMeta = (id: string) => PROVIDERS.find((p) => p.id === id);
  const activeMeta = providerMeta(selectedProvider);

  const handleSave = async () => {
    const raw = apiKeyInput.trim();
    if (!raw || raw.length < 8) {
      toast({ tone: 'error', title: 'Invalid key', detail: 'API key looks too short.' });
      return;
    }
    const cleanBaseUrl = baseUrlInput.trim() || null;
    if (activeMeta?.requiresBaseUrl && !cleanBaseUrl) {
      toast({
        tone: 'error',
        title: 'Base URL required',
        detail: 'Enter the OpenAI-compatible base URL for this custom endpoint.',
      });
      return;
    }
    const customModels = parseCustomModels(customModelsInput);
    setSaving(selectedProvider);
    try {
      const wsId = scope === 'workspace' && workspaceId ? workspaceId : null;
      await providerKeysApi.create({
        provider: selectedProvider,
        api_key: raw,
        workspace_id: wsId,
        ...(activeMeta?.showBaseUrl && cleanBaseUrl ? { base_url: cleanBaseUrl } : {}),
        ...(customModels.length > 0 ? { custom_models: customModels } : {}),
      });
      toast({
        tone: 'success',
        title: 'Key saved securely',
        detail: `${activeMeta?.label ?? selectedProvider} key stored encrypted with Fernet.`,
      });
      setApiKeyInput('');
      setBaseUrlInput('');
      setCustomModelsInput('');
      await load();
    } catch (err) {
      toast({
        tone: 'error',
        title: 'Save failed',
        detail: err instanceof Error ? err.message : 'Could not save key.',
      });
    } finally {
      setSaving(null);
    }
  };

  const handleValidate = async (k: ProviderKeyResponse) => {
    setValidating(k.id);
    try {
      const res = await providerKeysApi.validate(k.id);
      toast({
        tone: res.isValid ? 'success' : 'error',
        title: res.isValid ? 'Key verified' : 'Key invalid',
        detail: res.message,
      });
      await load();
    } catch (err) {
      toast({
        tone: 'error',
        title: 'Validation failed',
        detail: err instanceof Error ? err.message : 'Could not validate key.',
      });
    } finally {
      setValidating(null);
    }
  };

  const handleDelete = (k: ProviderKeyResponse) => {
    setPendingDelete(k);
  };

  const confirmDelete = async () => {
    const k = pendingDelete;
    if (!k) return;
    setDeleting(true);
    try {
      await providerKeysApi.delete(k.id);
      toast({ tone: 'success', title: 'Key removed', detail: `${k.provider} key deleted.` });
      await load();
      setPendingDelete(null);
    } catch (err) {
      toast({
        tone: 'error',
        title: 'Delete failed',
        detail: err instanceof Error ? err.message : 'Could not delete key.',
      });
    } finally {
      setDeleting(false);
    }
  };

  const handleToggle = async (k: ProviderKeyResponse) => {
    try {
      await providerKeysApi.update(k.id, { is_active: !k.isActive });
      await load();
    } catch (err) {
      toast({
        tone: 'error',
        title: 'Update failed',
        detail: err instanceof Error ? err.message : 'Could not update key state.',
      });
    }
  };

  const startEdit = (k: ProviderKeyResponse) => {
    setEditingId(k.id);
    setEditBaseUrl(k.baseUrl ?? '');
    setEditCustomModels((k.customModels ?? []).join(', '));
  };

  const handleSaveEdit = async (k: ProviderKeyResponse) => {
    const cleanBaseUrl = editBaseUrl.trim() || null;
    if (k.provider === 'custom' && !cleanBaseUrl) {
      toast({
        tone: 'error',
        title: 'Base URL required',
        detail: 'Custom OpenAI-compatible providers require a base URL.',
      });
      return;
    }
    setSavingEdit(true);
    try {
      await providerKeysApi.update(k.id, {
        ...(k.provider === 'custom' || k.provider === 'ollama' ? { base_url: cleanBaseUrl } : {}),
        custom_models: parseCustomModels(editCustomModels),
      });
      toast({
        tone: 'success',
        title: 'Endpoint updated',
        detail: `${providerMeta(k.provider)?.label ?? k.provider} models saved.`,
      });
      setEditingId(null);
      await load();
    } catch (err) {
      toast({
        tone: 'error',
        title: 'Update failed',
        detail: err instanceof Error ? err.message : 'Could not update endpoint.',
      });
    } finally {
      setSavingEdit(false);
    }
  };

  return (
    <section className="space-y-6" aria-label="Bring Your Own Key">
      {/* Header Info */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-4 rounded-xl bg-surface border border-border">
        <div className="flex items-start gap-3">
          <div className="p-2.5 rounded-lg bg-surface-200 text-text shrink-0 mt-0.5">
            <KeyIcon size={20} aria-hidden="true" />
          </div>
          <div>
            <h3 className="text-base font-semibold text-text">Bring Your Own Key (BYOK)</h3>
            <p className="mt-1 text-xs text-text-muted leading-relaxed max-w-xl">
              Connect your own LLM credentials. Saving a key automatically fetches that
              provider&apos;s live chat models into Chat. Keys are Fernet-encrypted at rest and
              resolved in order: workspace, then user, then platform fallback.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 self-start sm:self-center shrink-0">
          <Badge variant="success" size="sm">
            <ShieldIcon size={12} className="mr-1" aria-hidden="true" />
            Encrypted at rest
          </Badge>
        </div>
      </div>

      {/* Add key card */}
      <div className="rounded-xl border border-border bg-surface p-5 shadow-xs space-y-4">
        <h4 className="text-sm font-semibold text-text">Add provider credential</h4>

        <div className="grid gap-4 md:grid-cols-[220px_1fr] items-start">
          <div>
            <label
              htmlFor="provider-select"
              className="block text-xs font-medium text-text-secondary mb-1.5"
            >
              Provider
            </label>
            <select
              id="provider-select"
              value={selectedProvider}
              onChange={(e) => setSelectedProvider(e.target.value)}
              className="w-full bg-background border border-border rounded-lg px-3 py-2 text-sm text-text focus:outline-hidden focus:ring-1 focus:ring-accent"
            >
              {PROVIDERS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-text-dim">{activeMeta?.hint}</p>
          </div>

          <div className="space-y-3">
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label
                  htmlFor="api-key-input"
                  className="block text-xs font-medium text-text-secondary"
                >
                  API key
                </label>
                <button
                  type="button"
                  onClick={() => setShowKey((v) => !v)}
                  className="text-xs text-text-secondary hover:text-text hover:underline inline-flex items-center gap-1"
                >
                  {showKey ? (
                    <>
                      <EyeOffIcon size={12} aria-hidden="true" />
                      <span>Hide</span>
                    </>
                  ) : (
                    <>
                      <EyeIcon size={12} aria-hidden="true" />
                      <span>Show</span>
                    </>
                  )}
                </button>
              </div>
              <div className="flex gap-2">
                <input
                  id="api-key-input"
                  type={showKey ? 'text' : 'password'}
                  value={apiKeyInput}
                  onChange={(e) => setApiKeyInput(e.target.value)}
                  placeholder={activeMeta?.placeholder}
                  className="flex-1 bg-background border border-border rounded-lg px-3 py-2 text-sm font-mono text-text placeholder:text-text-dim focus:outline-hidden focus:ring-1 focus:ring-accent"
                  autoComplete="off"
                  spellCheck={false}
                />
                <Button
                  variant="primary"
                  size="md"
                  onClick={() => void handleSave()}
                  loading={!!saving}
                  disabled={
                    !apiKeyInput.trim() ||
                    (Boolean(activeMeta?.requiresBaseUrl) && !baseUrlInput.trim())
                  }
                >
                  Save key
                </Button>
              </div>
            </div>

            {activeMeta?.showBaseUrl && (
              <div>
                <label
                  htmlFor="provider-base-url-input"
                  className="block text-xs font-medium text-text-secondary mb-1.5"
                >
                  Base URL{activeMeta.requiresBaseUrl ? ' (required)' : ' (optional)'}
                </label>
                <input
                  id="provider-base-url-input"
                  type="url"
                  value={baseUrlInput}
                  onChange={(e) => setBaseUrlInput(e.target.value)}
                  placeholder={activeMeta.baseUrlPlaceholder ?? 'https://api.example.com/v1'}
                  className="w-full bg-background border border-border rounded-lg px-3 py-2 text-sm font-mono text-text placeholder:text-text-dim focus:outline-hidden focus:ring-1 focus:ring-accent"
                  spellCheck={false}
                />
              </div>
            )}

            {activeMeta?.supportsCustomModels && (
              <div>
                <label
                  htmlFor="provider-custom-models-input"
                  className="block text-xs font-medium text-text-secondary mb-1.5"
                >
                  Custom model IDs (comma-separated)
                </label>
                <input
                  id="provider-custom-models-input"
                  type="text"
                  value={customModelsInput}
                  onChange={(e) => setCustomModelsInput(e.target.value)}
                  placeholder="astra-1, deepseek/deepseek-r1"
                  className="w-full bg-background border border-border rounded-lg px-3 py-2 text-sm text-text placeholder:text-text-dim focus:outline-hidden focus:ring-1 focus:ring-accent"
                  spellCheck={false}
                />
                <p className="mt-1 text-xs text-text-dim">
                  Added model IDs appear directly in the Chat model selector.
                </p>
              </div>
            )}
          </div>
        </div>

        {/* Scope selector */}
        <div className="pt-3 border-t border-border flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-text-muted font-medium">Scope:</span>
            <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
              <button
                type="button"
                onClick={() => setScope('user')}
                className={`px-3 py-1 rounded-md text-xs font-medium transition-colors ${
                  scope === 'user'
                    ? 'bg-action text-action-fg shadow-xs'
                    : 'text-text-muted hover:text-text'
                }`}
              >
                User (Global)
              </button>
              <button
                type="button"
                onClick={() => setScope('workspace')}
                disabled={!workspaceId}
                title={
                  !workspaceId ? 'No workspace context' : 'Workspace override (highest priority)'
                }
                className={`px-3 py-1 rounded-md text-xs font-medium transition-colors ${
                  scope === 'workspace'
                    ? 'bg-action text-action-fg shadow-xs'
                    : 'text-text-muted hover:text-text disabled:opacity-40'
                }`}
              >
                Workspace Override
              </button>
            </div>
            <span className="text-text-dim">
              {scope === 'workspace'
                ? 'Applies exclusively to this workspace.'
                : 'Applies across all workspaces unless overridden.'}
            </span>
          </div>
          <span className="text-text-dim hidden md:inline">
            Ciphertext is never exposed in responses.
          </span>
        </div>
      </div>

      {/* Keys list */}
      <div className="space-y-3">
        <h4 className="text-sm font-semibold text-text">Configured provider keys</h4>

        {loading ? (
          <div className="space-y-2">
            {[1, 2].map((i) => (
              <div
                key={i}
                className="h-20 animate-pulse rounded-xl bg-surface border border-border"
              />
            ))}
          </div>
        ) : keys.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border p-8 text-center bg-surface/50">
            <div className="w-10 h-10 rounded-full bg-surface-hover flex items-center justify-center mx-auto mb-3 text-text-muted">
              <KeyIcon size={20} aria-hidden="true" />
            </div>
            <p className="text-sm font-medium text-text">No BYOK credentials configured</p>
            <p className="text-xs text-text-muted mt-1 max-w-md mx-auto">
              Add your API key above to use personal providers or custom models. Without one,
              Vaeloom uses platform defaults.
            </p>
          </div>
        ) : (
          <div className="grid gap-3">
            {keys.map((k) => {
              const isEditing = editingId === k.id;
              return (
                <div
                  key={k.id}
                  className={`rounded-xl border p-4 bg-surface transition-colors space-y-3 ${
                    !k.isActive
                      ? 'opacity-65 border-border'
                      : 'border-border hover:border-border-strong'
                  } ${k.isValid === false ? 'border-error/40 bg-error/5' : ''}`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2.5 flex-wrap">
                        <Badge variant="default" size="sm">
                          {providerMeta(k.provider)?.label ?? k.provider}
                        </Badge>
                        <span className="font-mono text-sm font-medium text-text">
                          {maskHint(k)}
                        </span>
                        <Badge
                          variant={
                            k.isValid === true
                              ? 'success'
                              : k.isValid === false
                                ? 'error'
                                : 'default'
                          }
                          size="sm"
                        >
                          {k.isValid === true ? (
                            <>
                              <CheckIcon size={12} className="mr-1" aria-hidden="true" />
                              valid
                            </>
                          ) : k.isValid === false ? (
                            <>
                              <AlertCircleIcon size={12} className="mr-1" aria-hidden="true" />
                              invalid
                            </>
                          ) : (
                            'unvalidated'
                          )}
                        </Badge>
                        <Badge variant={k.isActive ? 'info' : 'default'} size="sm">
                          {k.isActive ? 'active' : 'paused'}
                        </Badge>
                        <span className="text-xs text-text-dim">
                          {k.workspaceId ? 'Workspace' : 'User global'}
                        </span>
                      </div>

                      {k.baseUrl && (
                        <div className="mt-1.5 text-xs text-text-muted truncate">
                          Endpoint: <span className="font-mono text-text">{k.baseUrl}</span>
                        </div>
                      )}

                      {k.customModels && k.customModels.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {k.customModels.map((modelId) => (
                            <span
                              key={modelId}
                              className="rounded-md border border-border bg-surface-100 px-2 py-0.5 text-xs text-text-secondary"
                            >
                              {modelId}
                            </span>
                          ))}
                        </div>
                      )}

                      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-text-muted">
                        <span className="font-mono">prefix: {k.keyPrefix}</span>
                        <span>•</span>
                        <span>Updated {new Date(k.updatedAt).toLocaleDateString()}</span>
                        {k.lastValidatedAt && (
                          <>
                            <span>•</span>
                            <span>Checked {new Date(k.lastValidatedAt).toLocaleTimeString()}</span>
                          </>
                        )}
                        {k.validationError && (
                          <span className="text-error-fg truncate max-w-[280px]">
                            • {k.validationError}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0 flex-wrap">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => (isEditing ? setEditingId(null) : startEdit(k))}
                      >
                        {isEditing ? 'Cancel' : 'Models'}
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void handleValidate(k)}
                        loading={validating === k.id}
                      >
                        <RefreshCwIcon size={13} className="mr-1.5" aria-hidden="true" />
                        Validate
                      </Button>
                      <Button variant="secondary" size="sm" onClick={() => void handleToggle(k)}>
                        {k.isActive ? (
                          <>
                            <PauseIcon size={13} className="mr-1.5" aria-hidden="true" />
                            Pause
                          </>
                        ) : (
                          <>
                            <PlayIcon size={13} className="mr-1.5" aria-hidden="true" />
                            Enable
                          </>
                        )}
                      </Button>
                      <IconButton
                        aria-label="Delete key"
                        variant="danger"
                        size="sm"
                        onClick={() => handleDelete(k)}
                      >
                        <TrashIcon size={15} aria-hidden="true" />
                      </IconButton>
                    </div>
                  </div>

                  {isEditing && (
                    <div className="border-t border-border-subtle pt-3 grid gap-3 md:grid-cols-2">
                      {(k.provider === 'custom' || k.provider === 'ollama') && (
                        <div>
                          <label
                            htmlFor={`edit-base-url-${k.id}`}
                            className="block text-xs font-medium text-text-secondary mb-1"
                          >
                            Base URL
                          </label>
                          <input
                            id={`edit-base-url-${k.id}`}
                            type="url"
                            value={editBaseUrl}
                            onChange={(e) => setEditBaseUrl(e.target.value)}
                            placeholder="https://api.example.com/v1"
                            className="w-full bg-background border border-border rounded-lg px-3 py-1.5 text-xs font-mono text-text focus:outline-hidden focus:ring-1 focus:ring-accent"
                          />
                        </div>
                      )}
                      <div>
                        <label
                          htmlFor={`edit-custom-models-${k.id}`}
                          className="block text-xs font-medium text-text-secondary mb-1"
                        >
                          Custom model IDs (comma-separated)
                        </label>
                        <input
                          id={`edit-custom-models-${k.id}`}
                          type="text"
                          value={editCustomModels}
                          onChange={(e) => setEditCustomModels(e.target.value)}
                          placeholder="astra-1, deepseek/deepseek-r1"
                          className="w-full bg-background border border-border rounded-lg px-3 py-1.5 text-xs text-text focus:outline-hidden focus:ring-1 focus:ring-accent"
                        />
                      </div>
                      <div className="md:col-span-2 flex justify-end gap-2">
                        <Button variant="secondary" size="sm" onClick={() => setEditingId(null)}>
                          Cancel
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          loading={savingEdit}
                          onClick={() => void handleSaveEdit(k)}
                        >
                          Save changes
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Help Note */}
      <div className="rounded-xl border border-border bg-surface-100 p-4 text-xs text-text-muted space-y-2">
        <div className="font-semibold text-text flex items-center gap-1.5">
          <LockIcon size={14} className="text-text-secondary" aria-hidden="true" />
          <span>Security &amp; provider routing rules</span>
        </div>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Embeddings:</strong> Memory vectors use{' '}
            <code className="font-mono text-text">text-embedding-3-small</code> when OpenAI is
            configured.
          </li>
          <li>
            <strong>Custom models:</strong> Any model ID added under OpenRouter, Ollama, or a Custom
            OpenAI-compatible endpoint routes directly to that key and endpoint.
          </li>
          <li>
            <strong>Isolation:</strong> Keys are decrypted server-side only and are never returned
            to the browser or logged in traces.
          </li>
        </ul>
      </div>

      {/* Canonical Confirm Dialog */}
      <ConfirmDialog
        isOpen={pendingDelete !== null}
        onClose={() => (deleting ? undefined : setPendingDelete(null))}
        onConfirm={confirmDelete}
        title={`Remove ${providerMeta(pendingDelete?.provider ?? '')?.label ?? pendingDelete?.provider ?? ''} Key?`}
        message={`Are you sure you want to delete this credential (${pendingDelete?.keyHint || pendingDelete?.keyPrefix})? Agents relying on this provider will fall back to system defaults.`}
        confirmLabel="Delete Key"
        variant="danger"
        loading={deleting}
      />
    </section>
  );
}
