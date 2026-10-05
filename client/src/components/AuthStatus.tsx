'use client';

import { useSession, signIn, signOut } from 'next-auth/react';
import Link from 'next/link';

export default function AuthStatus() {
  const { data: session, status } = useSession();
  const loading = status === 'loading';

  if (loading) {
    return <div>Loading...</div>;
  }

  if (!session) {
    return (
      <div className="flex items-center space-x-4">
        <button 
          onClick={() => signIn()}
          className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
        >
          Sign in
        </button>
        <Link 
          href="/register"
          className="rounded-md bg-gray-200 px-4 py-2 text-sm font-medium text-gray-800 hover:bg-gray-300"
        >
          Register
        </Link>
      </div>
    );
  }

  return (
    <div className="flex items-center space-x-4">
      <p className="text-sm">
        <span className="font-medium">Signed in as:</span> {session.user?.email}
      </p>
      <button
        onClick={() => signOut()}
        className="rounded-md bg-gray-200 px-4 py-2 text-sm font-medium text-gray-800 hover:bg-gray-300"
      >
        Sign out
      </button>
    </div>
  );
} 