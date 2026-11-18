'use client';

import { ACTIVE_BRAND } from '@/lib/brand/registry';

/**
 * /device — OAuth-style device-code approval (ADR-055).
 *
 * Where the user lands after an agent (Claude Desktop, Claude Code,
 * a CLI…) prints "Open <verification_url> and enter ABCD-1234".
 *
 *   1. Take the user_code (auto-fill from ?user_code=… if present).
 *   2. GET /v1/auth/device/info to look up what's being approved.
 *   3. Show "Approve <client_name> for <your email>?" with a button.
 *   4. POST /v1/auth/device/approve → success page.
 *
 * Requires a NextAuth session (the back end enforces this); we
 * redirect to /login?next=/device?user_code=… if not signed in.
 */

import { useEffect, useState, Suspense } from 'react';
import { useSession } from 'next-auth/react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Icon } from '@/components/ui/icons';
import { BASE_URL } from '@/constants';

interface DeviceInfo {
    user_code: string;
    client_name: string | null;
    requested_at: string;
    expires_at: string;
    status: string;
}

function normaliseCode(s: string): string {
    return s.toUpperCase().replace(/[^A-Z0-9-]/g, '').slice(0, 9);
}

function DevicePageInner() {
    const router = useRouter();
    const params = useSearchParams();
    const { data: session, status: sessionStatus } = useSession();

    const initialCode = (params.get('user_code') || '').toUpperCase();
    const [code, setCode] = useState(initialCode);
    const [info, setInfo] = useState<DeviceInfo | null>(null);
    const [loading, setLoading] = useState(false);
    const [approving, setApproving] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [done, setDone] = useState(false);

    // Push unauthenticated users to /login, then bounce back here with
    // their user_code preserved.
    useEffect(() => {
        if (sessionStatus === 'unauthenticated') {
            const next = `/device${initialCode ? `?user_code=${initialCode}` : ''}`;
            router.replace(`/login?next=${encodeURIComponent(next)}`);
        }
    }, [sessionStatus, router, initialCode]);

    const lookup = async (rawCode: string) => {
        const normalised = normaliseCode(rawCode);
        if (!normalised || normalised.length < 4) {
            setInfo(null);
            return;
        }
        try {
            setLoading(true);
            setError(null);
            const r = await fetch(
                `${BASE_URL}/v1/auth/device/info?user_code=${encodeURIComponent(normalised)}`,
                { credentials: 'include' },
            );
            if (r.status === 404) {
                setInfo(null);
                setError(`No pending request for ${normalised}.`);
                return;
            }
            if (!r.ok) {
                throw new Error(`Lookup failed (${r.status})`);
            }
            const data = (await r.json()) as DeviceInfo;
            setInfo(data);
        } catch (e) {
            setInfo(null);
            setError(e instanceof Error ? e.message : 'Lookup failed');
        } finally {
            setLoading(false);
        }
    };

    // Auto-lookup if we arrived with ?user_code=
    useEffect(() => {
        if (sessionStatus === 'authenticated' && initialCode) {
            lookup(initialCode);
        }
    }, [sessionStatus, initialCode]);

    const handleApprove = async () => {
        if (!info) return;
        try {
            setApproving(true);
            setError(null);
            const r = await fetch(`${BASE_URL}/v1/auth/device/approve`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ user_code: info.user_code }),
            });
            if (!r.ok) {
                const detail = await r.text().catch(() => '');
                throw new Error(`Approve failed (${r.status}): ${detail}`);
            }
            setDone(true);
        } catch (e) {
            setError(e instanceof Error ? e.message : 'Approve failed');
        } finally {
            setApproving(false);
        }
    };

    if (sessionStatus === 'loading') {
        return (
            <main data-fs-page className="flex min-h-screen items-center justify-center bg-black text-white">
                <Icon name="loading" size={32} className="animate-spin" />
            </main>
        );
    }

    return (
        <main data-fs-page className="min-h-screen bg-black text-white pt-[120px] pb-32 px-6">
            <div className="max-w-xl mx-auto">
                <h1 className="text-3xl font-bold mb-2">Approve device access</h1>
                <p className="text-custom-gray-200 text-sm mb-6">
                    A command-line tool or agent is requesting an API key for your{' '}
                    {ACTIVE_BRAND.displayName} account. Type the code it printed below.
                </p>

                {error && (
                    <div className="bg-red-900/20 border border-red-500 rounded-lg p-3 mb-4 text-sm">
                        <Icon name="close" size={16} className="text-red-400 mr-2 inline" />
                        {error}
                    </div>
                )}

                {done ? (
                    <div className="bg-green-900/20 border border-green-500 rounded-lg p-6">
                        <h2 className="text-lg font-semibold text-green-300 mb-2">
                            Approved
                        </h2>
                        <p className="text-white text-sm mb-4">
                            The device should pick up its API key within a few seconds.
                            You can close this tab.
                        </p>
                        <Button onClick={() => router.push('/account')}>
                            Manage my API keys
                        </Button>
                    </div>
                ) : (
                    <div className="space-y-4">
                        <div>
                            <label className="text-sm">User code</label>
                            <Input
                                type="text"
                                placeholder="ABCD-1234"
                                value={code}
                                onChange={(e) => {
                                    const v = normaliseCode(e.target.value);
                                    setCode(v);
                                    setInfo(null);
                                }}
                                onBlur={() => code && lookup(code)}
                                className="font-mono uppercase tracking-widest"
                            />
                        </div>

                        <div className="flex gap-2">
                            <Button onClick={() => lookup(code)} disabled={!code || loading}>
                                {loading ? 'Looking up…' : 'Look up'}
                            </Button>
                        </div>

                        {info && (
                            <div className="bg-gray-900/50 border border-custom-gray-200 rounded-lg p-6">
                                <p className="text-sm text-custom-gray-200">Approve</p>
                                <p className="text-xl font-semibold mb-1">
                                    {info.client_name || 'an unnamed client'}
                                </p>
                                <p className="text-sm text-custom-gray-200 mb-4">
                                    to access {ACTIVE_BRAND.displayName} as{' '}
                                    <strong className="text-white">
                                        {session?.user?.email}
                                    </strong>
                                    . The agent will receive a personal API key with full
                                    account permissions, valid for 365 days. You can revoke
                                    it any time from{' '}
                                    <a
                                        href="/account"
                                        className="underline hover:text-white"
                                    >
                                        /account
                                    </a>
                                    .
                                </p>
                                <p className="text-xs text-custom-gray-200 mb-4">
                                    Status: <code>{info.status}</code> · expires{' '}
                                    {new Date(info.expires_at).toLocaleString()}
                                </p>
                                {info.status === 'pending' ? (
                                    <Button
                                        onClick={handleApprove}
                                        disabled={approving}
                                        className="w-full py-3 font-medium"
                                    >
                                        {approving ? 'Approving…' : 'Approve'}
                                    </Button>
                                ) : (
                                    <p className="text-yellow-400 text-sm">
                                        This request is no longer pending — ask the agent to
                                        start a fresh one.
                                    </p>
                                )}
                            </div>
                        )}
                    </div>
                )}

                <p className="text-xs text-custom-gray-200 mt-6">
                    Didn&apos;t expect this? Close the tab — no key is issued without
                    your approval.
                </p>
            </div>
        </main>
    );
}

export default function DevicePage() {
    return (
        <Suspense fallback={null}>
            <DevicePageInner />
        </Suspense>
    );
}
