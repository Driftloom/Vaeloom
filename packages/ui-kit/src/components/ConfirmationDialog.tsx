'use client';

import React, { useEffect, useState } from 'react';

import { Button } from './Button';
import { Input } from './Input';
import { Modal } from './Modal';

export interface ConfirmationDialogProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void | Promise<void>;
  title: string;
  description?: string;
  message?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  variant?: 'default' | 'destructive' | 'danger' | 'warning';
  loading?: boolean;
  /** When set, the user must type this exact string to enable the confirm button. */
  requireText?: string;
  /** Label shown above the confirmation input when `requireText` is set. */
  requireTextLabel?: string;
  /** Placeholder shown inside the confirmation input when `requireText` is set. */
  requireTextPlaceholder?: string;
}

export const ConfirmationDialog: React.FC<ConfirmationDialogProps> = ({
  isOpen,
  onClose,
  onConfirm,
  title,
  description,
  message,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  variant = 'default',
  loading = false,
  requireText,
  requireTextLabel,
  requireTextPlaceholder,
}) => {
  const [typed, setTyped] = useState('');

  useEffect(() => {
    if (!isOpen) setTyped('');
  }, [isOpen]);

  const text = message || description || '';
  const isDanger = variant === 'destructive' || variant === 'danger';
  const buttonVariant = isDanger ? 'danger' : variant === 'warning' ? 'secondary' : 'primary';
  const textMatches = !requireText || typed === requireText;

  return (
    <Modal isOpen={isOpen} onClose={loading ? () => {} : onClose} title={title} size="sm">
      <div className="space-y-4">
        <p className="text-sm text-text-secondary leading-relaxed">{text}</p>
        {requireText && (
          <Input
            label={requireTextLabel ?? `Type ${requireText} to confirm`}
            placeholder={requireTextPlaceholder ?? requireText}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            disabled={loading}
            autoComplete="off"
            spellCheck={false}
          />
        )}
        <div className="flex items-center justify-end gap-3 pt-2">
          <Button type="button" variant="ghost" size="sm" onClick={onClose} disabled={loading}>
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={buttonVariant}
            size="sm"
            loading={loading}
            disabled={loading || !textMatches}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </div>
      </div>
    </Modal>
  );
};
