import { useState } from 'react';

import { useSearchCats } from '../api/hooks';
import { CatCard } from '../components/CatCard';
import { PhotoDropzone, type SelectedPhoto } from '../components/PhotoDropzone';

export function FindCatPage() {
  const [photos, setPhotos] = useState<SelectedPhoto[]>([]);
  const search = useSearchCats();

  const changePhotos = (next: SelectedPhoto[]) => {
    setPhotos(next);
    search.reset();
  };

  return (
    <main className="min-h-screen bg-[#f7f7f7] px-6 py-12">
      <div className="mx-auto max-w-6xl">
        <h1 className="text-4xl font-bold tracking-tight text-[#222]">Find a Cat</h1>
        <p className="mt-2 text-gray-500">
          Upload a photo and we’ll show the most similar cats found by shelters. Your photo isn’t
          saved.
        </p>

        <div className="mt-8 max-w-2xl">
          <PhotoDropzone photos={photos} onChange={changePhotos} />
          <button
            type="button"
            disabled={photos.length === 0 || search.isPending}
            onClick={() => search.mutate(photos.map((photo) => photo.file))}
            className="mt-4 rounded-xl bg-[#222] px-6 py-3 font-semibold text-white hover:bg-black focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-[#222] disabled:cursor-not-allowed disabled:bg-gray-400"
          >
            {search.isPending ? 'Searching…' : 'Search'}
          </button>
        </div>

        <section aria-live="polite" className="mt-10">
          {search.isError && (
            <p role="alert" className="font-medium text-red-700">
              {search.error.message}
            </p>
          )}

          {search.data && search.data.length === 0 && (
            <div className="rounded-xl border border-gray-200 bg-white p-8 text-center">
              <h2 className="text-lg font-bold text-[#222]">No cats found yet</h2>
              <p className="mt-1 text-gray-500">Try a clearer photo of the cat’s face.</p>
            </div>
          )}

          {search.data && search.data.length > 0 && (
            <>
              <h2 className="text-2xl font-bold text-[#222]">
                {search.data.length} closest {search.data.length === 1 ? 'match' : 'matches'}
              </h2>
              <div className="mt-4 grid gap-6 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {search.data.map((result) => (
                  <CatCard key={result.cat_id} result={result} />
                ))}
              </div>
            </>
          )}
        </section>
      </div>
    </main>
  );
}
