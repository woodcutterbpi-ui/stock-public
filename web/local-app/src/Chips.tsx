interface PickChipProps {
  label: string;
  active?: boolean;
  tone?: 'manual' | 'exclude';
  unknown?: boolean;
  disabled?: boolean;
  title?: string;
  onClick?: () => void;
}

export default function PickChip({
  label,
  active = false,
  tone = 'manual',
  unknown = false,
  disabled = false,
  title,
  onClick,
}: PickChipProps) {
  const classes = ['pick-chip'];
  if (active) classes.push(`pick-chip--${tone}`);
  if (unknown) classes.push('pick-chip--unknown');
  return (
    <button
      type="button"
      className={classes.join(' ')}
      aria-pressed={active}
      disabled={disabled}
      title={title}
      onClick={onClick}
    >
      {label}
    </button>
  );
}
