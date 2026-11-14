interface MatchScoreBarProps {
  /** Similarity from 0 to 1. */
  similarity: number;
}

function strength(similarity: number): { label: string; color: string } {
  // Image similarity scores bunch together: even unrelated cats often score around 0.7.
  if (similarity >= 0.9) {
    return { label: 'Strong', color: 'bg-green-600' };
  }
  if (similarity >= 0.75) {
    return { label: 'Possible', color: 'bg-amber-500' };
  }
  return { label: 'Weak', color: 'bg-gray-400' };
}

export function MatchScoreBar({ similarity }: MatchScoreBarProps) {
  const percent = Math.round(similarity * 100);
  const { label, color } = strength(similarity);
  return (
    <div>
      <div className="flex items-baseline justify-between text-sm">
        <span className="font-semibold text-[#222]">{percent}% similar</span>
        <span className="text-gray-500">{label}</span>
      </div>
      <div className="mt-1 h-2 overflow-hidden rounded-full bg-gray-200" aria-hidden="true">
        <div className={`h-full rounded-full ${color}`} style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}
