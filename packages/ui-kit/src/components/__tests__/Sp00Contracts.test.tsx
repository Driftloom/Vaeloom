import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

import { ConfirmationDialog } from '../ConfirmationDialog';
import { Breadcrumb } from '../navigation/Breadcrumb';

describe('SP-00 foundation primitive contracts', () => {
  it('ConfirmationDialog gates confirm button on exact requireText match and resets on close', () => {
    const onConfirm = jest.fn();
    const onClose = jest.fn();
    const { rerender } = render(
      <ConfirmationDialog
        isOpen
        onClose={onClose}
        onConfirm={onConfirm}
        title="Delete workspace"
        message="This permanently removes workspace data."
        confirmLabel="Delete workspace"
        variant="danger"
        requireText="DELETE"
      />,
    );

    const confirmBtn = screen.getByRole('button', {
      name: 'Delete workspace',
    }) as HTMLButtonElement;
    expect(confirmBtn.disabled).toBe(true);
    fireEvent.click(confirmBtn);
    expect(onConfirm).not.toHaveBeenCalled();

    const input = screen.getByLabelText('Type DELETE to confirm');
    fireEvent.change(input, { target: { value: 'delete' } });
    expect(confirmBtn.disabled).toBe(true);

    fireEvent.change(input, { target: { value: 'DELETE' } });
    expect(confirmBtn.disabled).toBe(false);
    fireEvent.click(confirmBtn);
    expect(onConfirm).toHaveBeenCalledTimes(1);

    rerender(
      <ConfirmationDialog
        isOpen={false}
        onClose={onClose}
        onConfirm={onConfirm}
        title="Delete workspace"
        message="This permanently removes workspace data."
        confirmLabel="Delete workspace"
        variant="danger"
        requireText="DELETE"
      />,
    );
    rerender(
      <ConfirmationDialog
        isOpen
        onClose={onClose}
        onConfirm={onConfirm}
        title="Delete workspace"
        message="This permanently removes workspace data."
        confirmLabel="Delete workspace"
        variant="danger"
        requireText="DELETE"
      />,
    );
    expect((screen.getByLabelText('Type DELETE to confirm') as HTMLInputElement).value).toBe('');
    expect(
      (screen.getByRole('button', { name: 'Delete workspace' }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it('Breadcrumb uses the supplied linkComponent instead of raw anchor tags', () => {
    const CustomLink: React.FC<{ href: string; className?: string; children: React.ReactNode }> = ({
      href,
      className,
      children,
    }) => (
      <a href={href} className={className} data-router-link="true">
        {children}
      </a>
    );

    render(
      <Breadcrumb
        linkComponent={CustomLink}
        items={[
          { label: 'Workspace', href: '/workspace/ws-1' },
          { label: 'Memory', current: true },
        ]}
      />,
    );

    expect(screen.getByRole('link', { name: 'Workspace' }).getAttribute('data-router-link')).toBe(
      'true',
    );
    expect(screen.getByText('Memory').getAttribute('aria-current')).toBe('page');
  });
});
