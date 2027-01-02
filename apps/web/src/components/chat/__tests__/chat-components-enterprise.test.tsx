import '@testing-library/jest-dom';
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';

import { ChatModelSelector, type ChatModelSelectorProps } from '../ChatModelSelector';
import { ChatStylePopover } from '../ChatStylePopover';
import {
  ParallelAgentStreamCard,
  type ParallelAgentStreamCardProps,
} from '../ParallelAgentStreamCard';
import {
  ChatMemoryDrawer,
  type ChatMemoryDrawerProps,
  type MemoryDrawerPayload,
  type MemoryItem,
} from '../ChatMemoryDrawer';
import type { ModelOption, ParallelAgentOutput } from '../types';

// Mock react-markdown and remark-gfm
jest.mock('react-markdown', () => {
  return function MockReactMarkdown({ children }: { children: React.ReactNode }) {
    return <div data-testid="markdown">{children}</div>;
  };
});
jest.mock('remark-gfm', () => () => {});

// Mock SWR for ChatMemoryDrawer
let mockSwrData: MemoryDrawerPayload | undefined = undefined;
let mockSwrLoading = false;

jest.mock('swr', () => ({
  __esModule: true,
  default: jest.fn((key: string | null) => {
    if (!key) return { data: undefined, isLoading: false, error: undefined };
    return {
      data: mockSwrData,
      isLoading: mockSwrLoading,
      error: undefined,
    };
  }),
}));

const SAMPLE_MODELS: ModelOption[] = [
  {
    id: 'gpt-4o',
    name: 'GPT-4o',
    provider: 'openai',
    tier: 'powerful',
    contextWindow: 128000,
    maxTokens: 128000,
    inputCostPer1m: 2.5,
    outputCostPer1m: 10.0,
    description: 'Flagship omni model with high intelligence and vision.',
    isDefault: true,
  },
  {
    id: 'gpt-4o-mini',
    name: 'GPT-4o Mini',
    provider: 'openai',
    tier: 'fast',
    contextWindow: 128000,
    maxTokens: 128000,
    inputCostPer1m: 0.15,
    outputCostPer1m: 0.6,
    description: 'Fast, cost-efficient small model for agile sub-tasks.',
  },
  {
    id: 'claude-3-5-sonnet-20241022',
    name: 'Claude 3.5 Sonnet',
    provider: 'anthropic',
    tier: 'balanced',
    contextWindow: 200000,
    maxTokens: 200000,
    inputCostPer1m: 3.0,
    outputCostPer1m: 15.0,
    description: 'Premier balanced reasoning model for code and analysis.',
  },
  {
    id: 'gemini-1.5-pro',
    name: 'Gemini 1.5 Pro',
    provider: 'google',
    tier: 'powerful',
    contextWindow: 2000000,
    maxTokens: 2000000,
    inputCostPer1m: 3.5,
    outputCostPer1m: 10.5,
    description: 'Ultra-long context model for deep workspace document recall.',
  },
];

describe('Chat Enterprise UI Components', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockSwrData = undefined;
    mockSwrLoading = false;
  });

  // =========================================================================
  // 1. ChatModelSelector
  // =========================================================================
  describe('ChatModelSelector', () => {
    const defaultProps: ChatModelSelectorProps = {
      selectedModel: 'gpt-4o',
      onSelectModel: jest.fn(),
      availableModels: SAMPLE_MODELS,
      isLoading: false,
    };

    it('renders active model details without noisy temperature suffix on the trigger', () => {
      render(<ChatModelSelector {...defaultProps} />);

      const trigger = screen.getByTestId('chat-model-selector-trigger');
      expect(trigger).toBeInTheDocument();
      expect(trigger).toHaveAttribute('aria-label', 'Select model: GPT-4o');
      expect(trigger).toHaveAttribute('aria-expanded', 'false');

      expect(screen.getByText('GPT-4o')).toBeInTheDocument();
      expect(screen.queryByText('T:0.7')).not.toBeInTheDocument();
    });

    it('opens popover dialog on trigger button click and allows closing', () => {
      render(<ChatModelSelector {...defaultProps} />);

      const trigger = screen.getByTestId('chat-model-selector-trigger');
      fireEvent.click(trigger);

      expect(trigger).toHaveAttribute('aria-expanded', 'true');
      const popover = screen.getByTestId('chat-model-selector-popover');
      expect(popover).toBeInTheDocument();
      expect(screen.getByText('Models')).toBeInTheDocument();

      // Escape closes popover and restores focus to trigger
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.queryByTestId('chat-model-selector-popover')).not.toBeInTheDocument();
      expect(trigger).toHaveFocus();

      // Re-open and click trigger again to close
      fireEvent.click(trigger);
      expect(screen.getByTestId('chat-model-selector-popover')).toBeInTheDocument();
      fireEvent.click(trigger);
      expect(screen.queryByTestId('chat-model-selector-popover')).not.toBeInTheDocument();
    });

    it('filters models when tier tabs are selected', () => {
      render(<ChatModelSelector {...defaultProps} />);

      fireEvent.click(screen.getByTestId('chat-model-selector-trigger'));

      // Initially all 4 models should be rendered
      expect(screen.getByTestId('model-option-gpt-4o')).toBeInTheDocument();
      expect(screen.getByTestId('model-option-gpt-4o-mini')).toBeInTheDocument();
      expect(screen.getByTestId('model-option-claude-3-5-sonnet-20241022')).toBeInTheDocument();
      expect(screen.getByTestId('model-option-gemini-1.5-pro')).toBeInTheDocument();

      // Click "Reasoning" capability tab
      const reasoningTab = screen.getByRole('button', { name: /^reasoning$/i });
      fireEvent.click(reasoningTab);

      expect(screen.queryByTestId('model-option-gpt-4o-mini')).not.toBeInTheDocument();
      // Click "All" tab to reset filter
      fireEvent.click(screen.getByRole('button', { name: /^all$/i }));
      expect(screen.getByTestId('model-option-gpt-4o')).toBeInTheDocument();
    });

    it('calls onSelectModel and closes popover when a model option is clicked', () => {
      const onSelectModel = jest.fn();
      render(<ChatModelSelector {...defaultProps} onSelectModel={onSelectModel} />);

      fireEvent.click(screen.getByTestId('chat-model-selector-trigger'));

      const optionClaude = screen.getByTestId('model-option-claude-3-5-sonnet-20241022');
      fireEvent.click(optionClaude);

      expect(onSelectModel).toHaveBeenCalledTimes(1);
      expect(onSelectModel).toHaveBeenCalledWith('claude-3-5-sonnet-20241022', 'anthropic');
      expect(screen.queryByTestId('chat-model-selector-popover')).not.toBeInTheDocument();
    });

    it('closes popover on outside mousedown click', () => {
      render(
        <div>
          <div data-testid="outside-element">Outside</div>
          <ChatModelSelector {...defaultProps} />
        </div>,
      );

      fireEvent.click(screen.getByTestId('chat-model-selector-trigger'));
      expect(screen.getByTestId('chat-model-selector-popover')).toBeInTheDocument();

      fireEvent.mouseDown(screen.getByTestId('outside-element'));
      expect(screen.queryByTestId('chat-model-selector-popover')).not.toBeInTheDocument();
    });
  });

  // =========================================================================
  // 2. ChatStylePopover (temperature / response style)
  // =========================================================================
  describe('ChatStylePopover', () => {
    it('opens upward dialog, keeps temperature inside Advanced toggle, applies presets and effort, and restores focus on Escape', () => {
      const onTemperatureChange = jest.fn();
      const onReasoningEffortChange = jest.fn();
      render(
        <ChatStylePopover
          temperature={0.7}
          onTemperatureChange={onTemperatureChange}
          supportsReasoningEffort={true}
          reasoningEffort="auto"
          onReasoningEffortChange={onReasoningEffortChange}
        />,
      );

      const trigger = screen.getByTestId('chat-style-popover-trigger');
      expect(trigger).toHaveAttribute('aria-label', 'Response style: Balanced');
      fireEvent.click(trigger);

      expect(screen.getByTestId('chat-style-popover')).toBeInTheDocument();
      // Temperature slider is tucked under Advanced in default User mode
      expect(screen.queryByLabelText('Temperature slider')).not.toBeInTheDocument();
      fireEvent.click(screen.getByTestId('chat-style-advanced-toggle'));

      const slider = screen.getByLabelText('Temperature slider');
      fireEvent.change(slider, { target: { value: '0.45' } });
      expect(onTemperatureChange).toHaveBeenCalledWith(0.45);

      fireEvent.click(screen.getByRole('button', { name: /Precise/i }));
      expect(onTemperatureChange).toHaveBeenCalledWith(0.2);

      fireEvent.click(screen.getByRole('button', { name: /Creative/i }));
      expect(onTemperatureChange).toHaveBeenCalledWith(0.9);

      // Effort selector renders when model supports reasoning effort
      expect(screen.getByTestId('chat-effort-section')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'High' }));
      expect(onReasoningEffortChange).toHaveBeenCalledWith('high');

      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.queryByTestId('chat-style-popover')).not.toBeInTheDocument();
      expect(trigger).toHaveFocus();
    });

    it('hides effort selector when model does not support reasoning effort', () => {
      render(
        <ChatStylePopover
          temperature={0.7}
          onTemperatureChange={jest.fn()}
          supportsReasoningEffort={false}
          reasoningEffort="auto"
          onReasoningEffortChange={jest.fn()}
        />,
      );
      fireEvent.click(screen.getByTestId('chat-style-popover-trigger'));
      expect(screen.queryByTestId('chat-effort-section')).not.toBeInTheDocument();
    });

    it('shows Reasoning badge, Custom badge, and BYOK settings link in ChatModelSelector', () => {
      render(
        <ChatModelSelector
          selectedModel="o3-mini"
          onSelectModel={jest.fn()}
          workspaceId="ws-123"
          defaultOpen
          availableModels={[
            {
              id: 'o3-mini',
              name: 'OpenAI o3-mini',
              provider: 'openai',
              tier: 'powerful',
              maxTokens: 200000,
              supportsReasoningEffort: true,
              status: 'byok_required',
            },
            {
              id: 'astra-1',
              name: 'astra-1',
              provider: 'custom',
              tier: 'powerful',
              maxTokens: 128000,
              isCustom: true,
              status: 'ready',
            },
            {
              id: 'deepseek/deepseek-r1',
              name: 'deepseek/deepseek-r1',
              provider: 'openrouter',
              tier: 'powerful',
              maxTokens: 128000,
              isCustom: true,
              supportsReasoningEffort: true,
              status: 'ready',
            },
          ]}
        />,
      );

      expect(screen.getAllByText('Reasoning').length).toBe(2);
      const customOption = screen.getByTestId('model-option-astra-1');
      // Provider 'custom' should not duplicate the 'Custom' badge
      expect(customOption.textContent?.match(/Custom/g)?.length).toBe(1);
      // Unknown pricing/context must never invent $0.00 or 128k
      expect(customOption).not.toHaveTextContent('$0.00');
      const openrouterOption = screen.getByTestId('model-option-deepseek/deepseek-r1');
      expect(openrouterOption).toHaveTextContent('Custom');

      const settingsLink = screen.getByRole('link', { name: /Manage API keys & custom models/i });
      expect(settingsLink).toHaveAttribute('href', '/workspace/ws-123/settings?tab=byok');
    });

    it('shows Add API key empty state, Refresh button, and provider errors when zero models are connected', () => {
      const onRefresh = jest.fn();
      render(
        <ChatModelSelector
          selectedModel=""
          onSelectModel={jest.fn()}
          availableModels={[]}
          workspaceId="ws-999"
          onRefresh={onRefresh}
          defaultOpen
          providers={[
            {
              id: 'openai',
              label: 'OpenAI',
              status: 'error',
              modelCount: 0,
              error: 'OpenAI returned HTTP 401',
            },
            {
              id: 'openrouter',
              label: 'OpenRouter',
              status: 'missing_key',
              modelCount: 0,
            },
          ]}
        />,
      );

      expect(screen.getByTestId('chat-model-selector-trigger')).toHaveTextContent('Add key');
      expect(screen.getByTestId('chat-model-selector-empty')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: /Add API key/i })).toHaveAttribute(
        'href',
        '/workspace/ws-999/settings?tab=byok',
      );
      expect(screen.getByText(/OpenAI returned HTTP 401/)).toBeInTheDocument();
      expect(screen.getByRole('link', { name: /Fix key/i })).toHaveAttribute(
        'href',
        '/workspace/ws-999/settings?tab=byok&provider=openai',
      );
      fireEvent.click(screen.getByTestId('chat-models-refresh-btn'));
      expect(onRefresh).toHaveBeenCalledTimes(1);
    });

    it('closes on outside mousedown click', () => {
      render(
        <div>
          <div data-testid="outside-style">Outside</div>
          <ChatStylePopover temperature={0.2} onTemperatureChange={jest.fn()} />
        </div>,
      );

      const trigger = screen.getByTestId('chat-style-popover-trigger');
      expect(trigger).toHaveAttribute('aria-label', 'Response style: Precise');
      fireEvent.click(trigger);
      expect(screen.getByTestId('chat-style-popover')).toBeInTheDocument();

      fireEvent.mouseDown(screen.getByTestId('outside-style'));
      expect(screen.queryByTestId('chat-style-popover')).not.toBeInTheDocument();
    });
  });

  // =========================================================================
  // 3. ParallelAgentStreamCard
  // =========================================================================
  describe('ParallelAgentStreamCard', () => {
    const mockParallelOutputs: Record<string, ParallelAgentOutput> = {
      resume: {
        agentName: 'resume',
        status: 'streaming',
        phase: 'Tailoring Bullet Points',
        tokens: 'Refining impact statements with metric quantifiers...',
      },
      ats: {
        agentName: 'ats',
        status: 'completed',
        phase: 'Audit Complete',
        tokens: 'Identified 8 missing hard skills and 94% parseability.',
      },
    };

    it('returns null when parallelOutputs is empty', () => {
      const { container } = render(<ParallelAgentStreamCard parallelOutputs={{}} />);
      expect(container.firstChild).toBeNull();
    });

    it('renders specialist stream cards with phase, status, and tokens', () => {
      render(<ParallelAgentStreamCard parallelOutputs={mockParallelOutputs} isStreaming={true} />);

      expect(screen.getByTestId('parallel-agent-stream-container')).toBeInTheDocument();
      expect(screen.getByText('2 specialists')).toBeInTheDocument();
      expect(screen.getByText(/updating live/i)).toBeInTheDocument();

      // Resume agent card (streaming)
      const resumeCard = screen.getByTestId('parallel-stream-card-resume');
      expect(resumeCard).toBeInTheDocument();
      expect(resumeCard).toHaveTextContent('Resume Specialist');
      expect(resumeCard).toHaveTextContent('Tailoring Bullet Points');
      expect(resumeCard).toHaveTextContent('Refining impact statements with metric quantifiers...');

      // ATS agent card (completed)
      const atsCard = screen.getByTestId('parallel-stream-card-ats');
      expect(atsCard).toBeInTheDocument();
      expect(atsCard).toHaveTextContent('ATS Auditor');
      expect(atsCard).toHaveTextContent('Done');
      expect(atsCard).toHaveTextContent('Identified 8 missing hard skills and 94% parseability.');
    });

    it('renders error status badge and truthful fallback copy instead of analyzing placeholder', () => {
      const errorOutputs: Record<string, ParallelAgentOutput> = {
        job_search: {
          agent: 'job_search',
          status: 'error',
          tokens: '',
          error: 'Rate limit reached',
        },
      };

      render(<ParallelAgentStreamCard parallelOutputs={errorOutputs} />);

      const card = screen.getByTestId('parallel-stream-card-job_search');
      expect(card).toHaveTextContent('Error');
      expect(card).toHaveTextContent('Rate limit reached');
      expect(card).not.toHaveTextContent('Analyzing request…');
    });

    it('renders combined summary card when synthesisText is provided', () => {
      render(
        <ParallelAgentStreamCard
          parallelOutputs={mockParallelOutputs}
          synthesisText="Consensus reached: The candidate should highlight distributed systems engineering."
        />,
      );

      const synthesisCard = screen.getByTestId('parallel-synthesis-card');
      expect(synthesisCard).toBeInTheDocument();
      expect(synthesisCard).toHaveTextContent('Combined summary');
      expect(synthesisCard).toHaveTextContent(
        'Consensus reached: The candidate should highlight distributed systems engineering.',
      );
    });

    it('does not render Executive Synthesis card when synthesisText is omitted', () => {
      render(<ParallelAgentStreamCard parallelOutputs={mockParallelOutputs} />);
      expect(screen.queryByTestId('parallel-synthesis-card')).not.toBeInTheDocument();
    });
  });

  // =========================================================================
  // 4. ChatMemoryDrawer
  // =========================================================================
  describe('ChatMemoryDrawer', () => {
    const mockMemories: MemoryItem[] = [
      {
        id: 'mem-1',
        title: 'VP of Engineering Target Criteria',
        content: 'Candidate seeks enterprise SaaS leadership roles in high-scale platforms.',
        type: 'criterion',
      },
      {
        id: 'mem-2',
        title: 'Core System Skills',
        content: 'Expertise in Kubernetes, Go, Python, and event-driven architecture.',
        type: 'skill',
      },
    ];

    it('returns null when isOpen is false', () => {
      const { container } = render(
        <ChatMemoryDrawer isOpen={false} onClose={jest.fn()} workspaceId="ws-123" />,
      );
      expect(container.firstChild).toBeNull();
    });

    it('renders dialog, backdrop, and memories when isOpen is true', () => {
      mockSwrData = { memories: mockMemories };
      render(<ChatMemoryDrawer isOpen={true} onClose={jest.fn()} workspaceId="ws-123" />);

      expect(screen.getByRole('dialog', { name: 'Memory Vault' })).toBeInTheDocument();
      expect(screen.getByText('Memory Vault')).toBeInTheDocument();
      expect(screen.getByText('VP of Engineering Target Criteria')).toBeInTheDocument();
      expect(screen.getByText('Core System Skills')).toBeInTheDocument();
    });

    it('renders memories from a bare-array API response (GET /memories contract)', () => {
      mockSwrLoading = false;
      // GET /workspaces/{id}/memories returns MemoryResponse[] with no wrapper.
      mockSwrData = mockMemories;
      render(<ChatMemoryDrawer isOpen={true} onClose={jest.fn()} workspaceId="ws-123" />);

      expect(screen.getByTestId('memory-item-mem-1')).toBeInTheDocument();
      expect(screen.getByTestId('memory-item-mem-2')).toBeInTheDocument();
      expect(screen.getByText('VP of Engineering Target Criteria')).toBeInTheDocument();
      expect(screen.queryByText('No memories found')).not.toBeInTheDocument();
    });

    it('triggers onClose when close button or backdrop is clicked', () => {
      const onClose = jest.fn();
      mockSwrData = { memories: mockMemories };
      render(<ChatMemoryDrawer isOpen={true} onClose={onClose} workspaceId="ws-123" />);

      const closeBtn = screen.getByLabelText('Close memory drawer');
      fireEvent.click(closeBtn);
      expect(onClose).toHaveBeenCalledTimes(1);

      const backdrop = screen.getByTestId('chat-memory-drawer-backdrop');
      fireEvent.click(backdrop);
      expect(onClose).toHaveBeenCalledTimes(2);
    });

    it('triggers onClose when Escape key is pressed', () => {
      const onClose = jest.fn();
      mockSwrData = { memories: mockMemories };
      render(<ChatMemoryDrawer isOpen={true} onClose={onClose} workspaceId="ws-123" />);

      fireEvent.keyDown(window, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('filters memories dynamically according to search input', () => {
      mockSwrData = { memories: mockMemories };
      render(<ChatMemoryDrawer isOpen={true} onClose={jest.fn()} workspaceId="ws-123" />);

      const searchInput = screen.getByTestId('memory-search-input');
      expect(screen.getByTestId('memory-item-mem-1')).toBeInTheDocument();
      expect(screen.getByTestId('memory-item-mem-2')).toBeInTheDocument();

      // Search for 'Kubernetes'
      fireEvent.change(searchInput, { target: { value: 'Kubernetes' } });
      expect(screen.queryByTestId('memory-item-mem-1')).not.toBeInTheDocument();
      expect(screen.getByTestId('memory-item-mem-2')).toBeInTheDocument();

      // Clear search
      fireEvent.change(searchInput, { target: { value: '' } });
      expect(screen.getByTestId('memory-item-mem-1')).toBeInTheDocument();
      expect(screen.getByTestId('memory-item-mem-2')).toBeInTheDocument();
    });

    it('injects context and closes drawer when "Add to chat" is clicked', () => {
      const onRecallContext = jest.fn();
      const onClose = jest.fn();
      mockSwrData = { memories: mockMemories };

      render(
        <ChatMemoryDrawer
          isOpen={true}
          onClose={onClose}
          workspaceId="ws-123"
          onRecallContext={onRecallContext}
        />,
      );

      const injectButtons = screen.getAllByRole('button', { name: /^Add to chat$/i });
      fireEvent.click(injectButtons[0]);

      expect(onRecallContext).toHaveBeenCalledTimes(1);
      expect(onRecallContext).toHaveBeenCalledWith(
        '[Memory: VP of Engineering Target Criteria]\nCandidate seeks enterprise SaaS leadership roles in high-scale platforms.',
      );
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  // =========================================================================
  // 5. Negative Controls & Boundary Invariants (Honesty Mandate)
  // =========================================================================
  describe('Negative Controls & Boundary Invariants', () => {
    it('ChatModelSelector gracefully falls back when availableModels list is empty', () => {
      render(
        <ChatModelSelector
          selectedModel="custom-llm"
          onSelectModel={jest.fn()}
          availableModels={[]}
        />,
      );

      // Should not throw or crash; honestly shows "Add key" when zero live models are connected
      expect(screen.getByTestId('chat-model-selector-trigger')).toHaveTextContent('Add key');
    });

    it('ChatModelSelector safely renders models with missing optional metadata fields', () => {
      const minimalModel: ModelOption = {
        id: 'minimal-model',
        name: 'Minimal LLM',
        provider: 'ollama',
        tier: 'fast',
      };

      render(
        <ChatModelSelector
          selectedModel="minimal-model"
          onSelectModel={jest.fn()}
          availableModels={[minimalModel]}
        />,
      );

      fireEvent.click(screen.getByTestId('chat-model-selector-trigger'));
      expect(screen.getByTestId('model-option-minimal-model')).toBeInTheDocument();
      expect(screen.getAllByText('Minimal LLM')).toHaveLength(2);
    });

    it('ParallelAgentStreamCard safely handles unknown agent identifiers with sensible fallback', () => {
      const unknownOutputs: Record<string, ParallelAgentOutput> = {
        custom_researcher_agent: {
          agentName: 'custom_researcher_agent',
          status: 'completed',
          tokens: 'Custom agent findings',
        },
      };

      render(<ParallelAgentStreamCard parallelOutputs={unknownOutputs} />);

      const card = screen.getByTestId('parallel-stream-card-custom_researcher_agent');
      expect(card).toBeInTheDocument();
      expect(card).toHaveTextContent('custom researcher agent');
      expect(card).toHaveTextContent('Specialist Agent');
      expect(card).toHaveTextContent('Custom agent findings');
    });

    it('ChatMemoryDrawer displays truthful empty state without fabricating records on empty fetch', () => {
      mockSwrData = { memories: [] };

      render(<ChatMemoryDrawer isOpen={true} onClose={jest.fn()} workspaceId="ws-empty" />);

      expect(screen.getByText('No memories found')).toBeInTheDocument();
      expect(screen.getByText(/Save key replies/i)).toBeInTheDocument();
      expect(screen.queryByTestId(/memory-item-/)).not.toBeInTheDocument();
    });

    it('ChatMemoryDrawer displays loading state when fetching memories', () => {
      mockSwrLoading = true;
      mockSwrData = undefined;

      render(<ChatMemoryDrawer isOpen={true} onClose={jest.fn()} workspaceId="ws-loading" />);

      expect(screen.getByText('Loading memories…')).toBeInTheDocument();
    });
  });
});
