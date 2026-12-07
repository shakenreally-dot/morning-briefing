interface BrandMarkProps {
  size?: number;
  className?: string;
}

/**
 * Original geometric-editorial "S" monogram for Shaken Workbench.
 * Inspired by letterpress ink curves and registration marks — zero third-party imitation.
 */
export function BrandMark({ size = 22, className }: BrandMarkProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={className}
    >
      {/* Subtle architectural editorial corner brackets */}
      <path
        d="M3.5 9.5V3.5H9.5M28.5 22.5V28.5H22.5"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeOpacity="0.34"
        strokeLinecap="square"
      />
      {/* Sculpted editorial letterpress S curve */}
      <path
        d="M22.2 10.1C21.3 7.9 19 6.6 16.1 6.6C12.3 6.6 9.8 8.7 9.8 11.4C9.8 14.2 12.1 15.4 16.2 16.2C20.5 17 22.8 18.4 22.8 21.3C22.8 24.3 20.1 26.2 15.9 26.2C12.6 26.2 10.1 24.7 9.2 22.2"
        stroke="currentColor"
        strokeWidth="2.35"
        strokeLinecap="round"
      />
      {/* Delicate letterpress terminal serifs */}
      <path
        d="M22.4 7.3V10.6M9.1 21.7V25"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="square"
      />
      {/* Signature restrained coral ink registration diamond */}
      <polygon
        points="25.8,4.6 27.6,6.4 25.8,8.2 24,6.4"
        fill="var(--accent-coral)"
      />
    </svg>
  );
}
