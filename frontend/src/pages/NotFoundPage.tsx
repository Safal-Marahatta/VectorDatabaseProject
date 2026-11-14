import { Link } from 'react-router-dom';

export function NotFoundPage() {
  return (
    <main className="px-6 py-24 text-center">
      <h1 className="text-3xl font-bold text-[#222]">Page not found</h1>
      <Link to="/" className="mt-4 inline-block text-gray-600 underline">
        Back to home
      </Link>
    </main>
  );
}
