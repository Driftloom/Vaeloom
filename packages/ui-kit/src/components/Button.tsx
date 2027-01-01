import React from 'react';

import { Spinner } from './Spinner';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'outline';
  size?: 'sm' | 'md' | 'lg';
  loading?: boolean;
  fullWidth?: boolean;
}

export const Button: React.FC<ButtonProps> = ({
  variant = 'primary',
  size = 'md',
  loading = false,
  fullWidth = false,
  disabled,
  children,
  className = '',
  ...props
}) => {
  // Canonical base. `focus-visible` (not `focus`) is deliberate: the global
  // `:focus-visible` outline in globals.css is the keyboard indicator, and a
  // bare `focus:` ring duplicated it on every mouse click. The `.btn-*` class
  // aliases in globals.css use the same focus-visible contract so both
  // surfaces render an identical indicator.
  const base =
    'inline-flex items-center justify-center font-medium rounded-lg transition-colors focus:outline-hidden focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:opacity-50 disabled:cursor-not-allowed';

  const variants: Record<string, string> = {
    // Canonical primary action family — indigo with guaranteed-contrast label.
    primary:
      'bg-action text-action-fg hover:bg-action-hover active:bg-action-active focus-visible:ring-accent',
    secondary:
      'bg-surface-hover text-text hover:bg-surface-active focus-visible:ring-border border border-border-strong',
    outline:
      'bg-transparent text-text hover:bg-surface-hover focus-visible:ring-border border border-border',
    ghost: 'bg-transparent text-text hover:bg-surface-hover focus-visible:ring-border',
    // Destructive actions use the semantic error color, not the accent.
    // `active:bg-error-active` is a real token (--error-active, all 3 themes)
    // rather than the `bg-error/80` alpha hack, so the pressed state is defined
    // by the palette instead of a hard-coded opacity.
    danger:
      'bg-error text-error-on-solid hover:bg-error/90 active:bg-error-active focus-visible:ring-error',
  };

  const sizes: Record<string, string> = {
    sm: 'px-3 py-1.5 text-sm',
    md: 'px-4 py-2 text-sm',
    lg: 'px-6 py-3 text-base',
  };

  const classes = [base, variants[variant], sizes[size], fullWidth ? 'w-full' : '', className]
    .filter(Boolean)
    .join(' ');

  return (
    <button
      // Default to "button": inside a <form> a bare <button> submits, so a
      // Button used for a dismiss/cancel/toggle action would submit the form by
      // accident. An explicit type={props.type} still wins.
      type={props.type ?? 'button'}
      className={classes}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      {loading && <Spinner className="mr-2" size="sm" />}
      {children}
    </button>
  );
};
