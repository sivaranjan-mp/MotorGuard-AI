export function AdvisoryBanner() {
  return (
    <div
      className="advisory-banner"
      role="region"
      aria-label="Advisory safety notice"
    >
      <span className="advisory-pill" aria-hidden="true">
        ADVISORY ONLY
      </span>
      <p className="advisory-text">
        Monitoring is advisory. Motor protection is performed by independent
        hardware.
      </p>
    </div>
  );
}
