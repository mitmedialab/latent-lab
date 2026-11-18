'use client';

import { Suspense, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import MirrorSignIn from '@/components/brand/mirror/SignIn';
import FilescapeSignIn from '@/components/brand/filescape/SignIn';
import { BASE_URL } from '@/constants';

function ResetPasswordForm() {
  const searchParams = useSearchParams();
  const token = searchParams.get('token') || '';
  const email = searchParams.get('email') || '';

  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState('');

  const linkIsValid = Boolean(token && email);
  const router = useRouter();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');

    if (password !== confirmPassword) {
      setError('Passwords do not match');
      return;
    }
    if (password.length < 8) {
      setError('Password must be at least 8 characters long');
      return;
    }

    setIsLoading(true);
    try {
      const response = await fetch(`${BASE_URL}/v1/auth/password/reset`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, token, new_password: password }),
      });

      if (response.ok) {
        setSuccess(true);
      } else if (response.status === 400) {
        setError(
          'This reset link is invalid or has expired. Please request a new one.'
        );
      } else {
        setError('Something went wrong. Please try again.');
      }
    } catch (err) {
      setError('Something went wrong. Please try again.');
      console.error('Password reset error:', err);
    } finally {
      setIsLoading(false);
    }
  };

  // Algorithmic Mirror: the reset view of its sign-in screen (mirror-design/mirror-signin.html).
  if (ACTIVE_BRAND.slug === 'mirror') {
    return (
      <MirrorSignIn
        reset={{ email, token }}
        onSignedIn={() => {
          router.push('/app');
          router.refresh();
        }}
      />
    );
  }

  if (ACTIVE_BRAND.slug === 'filescape') {
    return (
      <FilescapeSignIn
        reset={{ email, token }}
        onSignedIn={() => {
          router.push('/app');
          router.refresh();
        }}
      />
    );
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center p-24">
      <div className="w-full max-w-md space-y-8 rounded-lg bg-white p-8 shadow-md">
        <div>
          <h2 className="text-center text-3xl font-bold tracking-tight text-gray-900">
            Choose a new password
          </h2>
          {linkIsValid && !success && (
            <p className="mt-2 text-center text-sm text-gray-600">
              Resetting the password for {email}
            </p>
          )}
        </div>

        {!linkIsValid ? (
          <div className="space-y-6">
            <div className="rounded-md bg-red-50 p-4">
              <div className="text-sm text-red-700">
                This reset link is invalid or incomplete.
              </div>
            </div>
            <p className="text-center text-sm text-gray-600">
              <Link href="/forgot-password" className="font-medium text-indigo-600 hover:text-indigo-500">
                Request a new reset link
              </Link>
            </p>
          </div>
        ) : success ? (
          <div className="space-y-6">
            <div className="rounded-md bg-green-50 p-4">
              <div className="text-sm text-green-700">
                Your password has been reset. You can now sign in with your new
                password.
              </div>
            </div>
            <p className="text-center text-sm text-gray-600">
              <Link href="/app?login=true" className="font-medium text-indigo-600 hover:text-indigo-500">
                Go to sign in
              </Link>
            </p>
          </div>
        ) : (
          <form className="mt-8 space-y-6" onSubmit={handleSubmit}>
            <div className="space-y-4 rounded-md shadow-sm">
              <div>
                <label htmlFor="password" className="block text-sm font-medium text-gray-700">
                  New password
                </label>
                <input
                  id="password"
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-indigo-500 sm:text-sm"
                />
                <p className="mt-1 text-xs text-gray-500">
                  Must be at least 8 characters
                </p>
              </div>
              <div>
                <label htmlFor="confirm-password" className="block text-sm font-medium text-gray-700">
                  Confirm new password
                </label>
                <input
                  id="confirm-password"
                  name="confirm-password"
                  type="password"
                  autoComplete="new-password"
                  required
                  minLength={8}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-indigo-500 sm:text-sm"
                />
              </div>
            </div>

            {error && (
              <div className="rounded-md bg-red-50 p-4">
                <div className="text-sm text-red-700">
                  {error}{' '}
                  {error.includes('expired') && (
                    <Link href="/forgot-password" className="font-medium underline">
                      Request a new link
                    </Link>
                  )}
                </div>
              </div>
            )}

            <div>
              <button
                type="submit"
                disabled={isLoading}
                className="group relative flex w-full justify-center rounded-md border border-transparent bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2"
              >
                {isLoading ? 'Resetting...' : 'Reset password'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

export default function ResetPasswordPage() {
  // useSearchParams requires a Suspense boundary during prerender.
  return (
    <Suspense fallback={null}>
      <ResetPasswordForm />
    </Suspense>
  );
}
