import React from 'react';

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  error?: string;
  helperText?: string;
  onChange?: (e: React.ChangeEvent<HTMLInputElement>) => void;
}

export const Input: React.FC<InputProps> = ({
  label,
  error,
  helperText,
  id,
  className = '',
  ...props
}) => {
  const generatedId = React.useId();
  const inputId = id || generatedId;
  const isCheckbox = props.type === 'checkbox';

  const baseClasses =
    'block rounded-lg border bg-surface-100 px-3 py-2 text-sm text-text shadow-xs transition-colors placeholder:text-text-muted focus:outline-hidden focus:ring-2 focus:ring-offset-0 disabled:opacity-50 disabled:cursor-not-allowed';
  const widthClasses = isCheckbox ? '' : 'w-full';
  const normalClasses = 'border-border-control focus:border-accent focus:ring-accent/20';
  const errorClasses = 'border-error focus:border-error focus:ring-error/20';

  return (
    <div className={`space-y-1 ${isCheckbox ? 'w-auto' : 'w-full'}`}>
      {label && (
        <label htmlFor={inputId} className="block text-sm font-medium text-text">
          {label}
        </label>
      )}
      <input
        id={inputId}
        className={`${baseClasses} ${widthClasses} ${error ? errorClasses : normalClasses} ${className}`}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${inputId}-error` : undefined}
        {...props}
      />
      {error && (
        <p id={`${inputId}-error`} className="text-sm text-error" role="alert">
          {error}
        </p>
      )}
      {helperText && !error && <p className="text-sm text-text-muted">{helperText}</p>}
    </div>
  );
};
