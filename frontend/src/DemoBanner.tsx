import type { AppConfig } from "./config";

/** "Public demo — uploads disabled. Source on GitHub." Full-width on the
 *  slide list; `compact` is the pill in the viewer's top bar. */
export function DemoBanner({ config, compact }: { config: AppConfig; compact?: boolean }) {
  if (!config.demoMode) return null;
  const source = config.sourceUrl ? (
    <a href={config.sourceUrl} target="_blank" rel="noreferrer">
      Source on GitHub
    </a>
  ) : null;
  if (compact) {
    return (
      <span className="demo-pill mono" title="Public demo — uploads disabled">
        public demo{source && <> · {source}</>}
      </span>
    );
  }
  return (
    <div className="demo-banner" role="note">
      Public demo — uploads disabled.{source && <> {source}.</>}
    </div>
  );
}
