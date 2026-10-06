import Link from "next/link";

export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <circle className="ring" cx="12" cy="12" r="9" />
      <circle className="ring" cx="12" cy="12" r="4.5" />
      <line className="sweep" x1="12" y1="12" x2="19" y2="7" />
      <circle className="dot" cx="16.5" cy="9.5" r="1.5" />
    </svg>
  );
}

export function Wordmark({ small }: { small?: boolean }) {
  return (
    <Link
      className="brand"
      href="/"
      aria-label="JobRadar — beranda"
      style={small ? { fontSize: 18 } : undefined}
    >
      <BrandMark />
      JobRadar
    </Link>
  );
}
