import type { SearchResult } from '../api/hooks';
import { MatchScoreBar } from './MatchScoreBar';

function formatDate(isoDate: string): string {
  return new Date(`${isoDate}T00:00:00`).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

export function CatCard({ result }: { result: SearchResult }) {
  const name = result.intake_name ?? 'Unnamed cat';
  return (
    <article className="flex flex-col overflow-hidden rounded-xl border border-gray-200 bg-white">
      <img
        src={result.best_photo_url}
        alt={`Closest matching photo of ${name}`}
        className="aspect-square w-full object-cover"
      />
      <div className="flex flex-1 flex-col gap-3 p-4">
        <MatchScoreBar similarity={result.similarity} />
        <div>
          <h3 className="text-lg font-bold text-[#222]">{name}</h3>
          <p className="text-sm capitalize text-gray-500">
            {result.pattern} · {result.sex}
          </p>
        </div>
        <p className="text-sm text-gray-600">
          <span className="font-medium text-[#222]">{result.shelter_name}</span>
          <br />
          {result.shelter_address}
          <br />
          Found {formatDate(result.found_date)}
        </p>
        {result.shelter_phone && (
          <a
            href={`tel:${result.shelter_phone}`}
            className="mt-auto rounded-xl border border-[#222] px-4 py-2 text-center text-sm font-semibold text-[#222] hover:bg-gray-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#222]"
          >
            Contact shelter
          </a>
        )}
      </div>
    </article>
  );
}
