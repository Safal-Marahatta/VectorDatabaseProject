import { Link } from 'react-router-dom';

import { ApiStatus } from '../components/ApiStatus';
import { CatIllustration } from '../components/CatIllustration';

const STEPS = [
  { title: 'Upload a photo', text: 'Add one or more clear photos of the cat.' },
  { title: 'We compare it', text: 'An image model compares it with cats found by shelters.' },
  { title: 'Contact the shelter', text: 'See the closest matches and call the shelter directly.' },
];

export function HomePage() {
  return (
    <main>
      <section className="bg-[#f7f7f7] px-6 py-20">
        <div className="mx-auto grid max-w-6xl items-center gap-10 md:grid-cols-2">
          <div>
            <h1 className="text-5xl font-bold tracking-tight text-[#222] sm:text-7xl">
              Find a Cat
            </h1>
            <p className="mt-4 text-lg text-gray-500">
              Upload a photo of a cat and find matching cats from our database.
            </p>
            <Link
              to="/find"
              className="mt-8 inline-block rounded-xl bg-[#222] px-6 py-3 font-semibold text-white hover:bg-black focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-[#222]"
            >
              Upload a Photo
            </Link>
          </div>
          <div className="flex justify-center">
            <CatIllustration />
          </div>
        </div>
      </section>

      <section className="px-6 py-16">
        <div className="mx-auto max-w-6xl">
          <h2 className="text-2xl font-bold text-[#222]">How it works</h2>
          <ol className="mt-6 grid gap-6 md:grid-cols-3">
            {STEPS.map((step, index) => (
              <li key={step.title} className="rounded-xl border border-gray-200 p-6">
                <p className="text-sm font-semibold text-gray-500">Step {index + 1}</p>
                <h3 className="mt-1 text-lg font-bold text-[#222]">{step.title}</h3>
                <p className="mt-1 text-gray-600">{step.text}</p>
              </li>
            ))}
          </ol>
          <div className="mt-10">
            <ApiStatus />
          </div>
        </div>
      </section>
    </main>
  );
}
