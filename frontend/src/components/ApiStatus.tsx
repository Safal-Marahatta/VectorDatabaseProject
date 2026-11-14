import { ApiError } from '../api/client';
import { useHealth } from '../api/hooks';

function describe(error: Error | null, isPending: boolean): { label: string; dot: string } {
  if (error instanceof ApiError && error.code === 'database_unavailable') {
    return { label: 'API connected, database unavailable', dot: 'bg-amber-500' };
  }
  if (error) {
    return { label: 'API not reachable', dot: 'bg-red-500' };
  }
  if (isPending) {
    return { label: 'Checking API…', dot: 'bg-gray-400' };
  }
  return { label: 'API connected', dot: 'bg-green-500' };
}

export function ApiStatus() {
  const { error, isPending } = useHealth();
  const { label, dot } = describe(error, isPending);

  return (
    <p role="status" className="inline-flex items-center gap-2 text-sm text-gray-600">
      <span aria-hidden="true" className={`h-2 w-2 rounded-full ${dot}`} />
      {label}
    </p>
  );
}
