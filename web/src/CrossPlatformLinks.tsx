import { ExternalLink } from 'lucide-react';
import { buildCrossPlatformUrl, hasCrossPlatformContext, normalizeCrossPlatformContext } from './crossPlatform.ts';
import type { CrossPlatformContext } from './crossPlatform.ts';

const TARGETS = [
  { platform: 'mock', label: '在 Mock 查看' },
  { platform: 'check', label: '在对账查看' },
] as const;

export function CrossPlatformLinks({
  params,
  compact = false,
}: {
  params: Partial<CrossPlatformContext>;
  compact?: boolean;
}) {
  const context = normalizeCrossPlatformContext(params);
  if (!hasCrossPlatformContext(context)) return null;
  return (
    <span className={`cross-platform-links ${compact ? 'compact' : ''}`}>
      {TARGETS.map(({ platform, label }) => (
        <a
          key={platform}
          className={compact ? 'cross-platform-link' : 'btn ghost small'}
          href={buildCrossPlatformUrl(platform, context)}
          target="_blank"
          rel="noopener noreferrer"
          title={`${label}（在新标签页打开）`}
        >
          <ExternalLink size={compact ? 11 : 13} aria-hidden="true" />
          {label}
        </a>
      ))}
    </span>
  );
}
