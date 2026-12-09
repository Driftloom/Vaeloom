import type { Metadata } from 'next';
import type { ReactNode } from 'react';

/**
 * The (auth) pages navigate client-side, so a page that does not declare its
 * own title inherits whatever the previous page set - the wizard was showing
 * "Sign in | Vaeloom" in the tab through the entire setup flow.
 */
export const metadata: Metadata = {
  title: 'Set up your workspace | Vaeloom',
  description: 'Tailor your AI agents and data integrations to your career goals.',
};

export default function OnboardingLayout({ children }: { children: ReactNode }) {
  return children;
}
