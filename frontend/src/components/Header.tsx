import { Link, NavLink } from 'react-router-dom';

function navClass({ isActive }: { isActive: boolean }): string {
  return isActive ? 'font-semibold text-[#222]' : 'text-gray-600 hover:text-[#222]';
}

export function Header() {
  return (
    <header className="border-b border-gray-200 bg-white">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
        <Link to="/" className="text-xl font-bold text-[#222]">
          Feline Finder
        </Link>
        <nav aria-label="Main" className="flex gap-6">
          <NavLink to="/" end className={navClass}>
            Home
          </NavLink>
          <NavLink to="/find" className={navClass}>
            Find a Cat
          </NavLink>
        </nav>
      </div>
    </header>
  );
}
