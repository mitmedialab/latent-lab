'use client';

import { ACTIVE_BRAND } from '@/lib/brand/registry';

/**
 * /account — user account settings.
 *
 * Today only hosts the API key management panel (ADR-054). Add more
 * sections here as account features grow.
 */

import { useEffect, useState } from 'react';
import { signOut, useSession } from 'next-auth/react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/form/input';
import { Icon } from '@/components/ui/icons';
import { BASE_URL } from '@/constants';
import { useTenantSession } from '@/hooks/useTenantSession';
import MirrorAccount from '@/components/brand/mirror/Account';
import GuideModal from '@/components/GuideModal';
import InfoModal from '@/components/InfoModal';
import AISettingsModal from '@/components/AISettingsModal';

interface ApiKeyListItem {
    id: number;
    name: string;
    prefix: string;
    last_used_at: string | null;
    expires_at: string | null;
    revoked_at: string | null;
    created_at: string;
}

interface CreateResponse extends ApiKeyListItem {
    key: string;
}

const DEFAULT_EXPIRY_DAYS = 365;

export default function AccountPage() {
    const router = useRouter();
    const { data: session, status: sessionStatus } = useSession();
    const { isTenantUser, tenantSlug, tenantExternalId } = useTenantSession();

    const [keys, setKeys] = useState<ApiKeyListItem[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const [showCreate, setShowCreate] = useState(false);
    const [newName, setNewName] = useState('');
    const [newExpiry, setNewExpiry] = useState<number | null>(DEFAULT_EXPIRY_DAYS);
    const [creating, setCreating] = useState(false);
    const [justCreated, setJustCreated] = useState<CreateResponse | null>(null);
    // Algorithmic Mirror's account view (mirror-design/mirror-home.html #account).
    const isMirror = ACTIVE_BRAND.slug === 'mirror';
    const [mirrorCount, setMirrorCount] = useState<number | null>(null);
    const [mirrorModal, setMirrorModal] = useState<'guide' | 'about' | 'settings' | null>(null);

    // Redirect to /login if unauthenticated. The API-key endpoints
    // require a session cookie, so we don't even try the call until we
    // know the user is signed in.
    useEffect(() => {
        if (sessionStatus === 'unauthenticated') {
            router.replace('/login');
        }
    }, [sessionStatus, router]);

    const fetchKeys = async () => {
        try {
            setLoading(true);
            setError(null);
            const r = await fetch(`${BASE_URL}/v1/auth/api-keys`, {
                credentials: 'include',
            });
            if (!r.ok) {
                throw new Error(`Failed to load keys (${r.status})`);
            }
            const data = (await r.json()) as ApiKeyListItem[];
            setKeys(data);
        } catch (e) {
            setError(e instanceof Error ? e.message : 'Failed to load keys');
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        if (sessionStatus === 'authenticated') {
            fetchKeys();
        }
    }, [sessionStatus]);

    // Mirror shows how many mirrors the account owns (the same list the
    // home screen reads).
    useEffect(() => {
        if (!isMirror || sessionStatus !== 'authenticated') return;
        const id = session?.user?.id;
        const email = session?.user?.email;
        fetch(`${BASE_URL}/dataset`, { credentials: 'include' })
            .then((r) => (r.ok ? r.json() : null))
            .then((list: Array<{ owner_id?: string; email?: string }> | null) => {
                if (Array.isArray(list)) setMirrorCount(list.filter((d) => d.owner_id === id || d.email === email).length);
            })
            .catch(() => {});
    }, [isMirror, sessionStatus, session?.user?.id, session?.user?.email]);

    const handleCreate = async () => {
        if (!newName.trim()) return;
        await createKey(newName.trim(), newExpiry);
    };

    const createKey = async (name: string, expiresInDays: number | null) => {
        try {
            setCreating(true);
            setError(null);
            const r = await fetch(`${BASE_URL}/v1/auth/api-keys`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name,
                    expires_in_days: expiresInDays,
                }),
            });
            if (!r.ok) {
                const detail = await r.text().catch(() => '');
                throw new Error(`Create failed (${r.status}): ${detail}`);
            }
            const data = (await r.json()) as CreateResponse;
            setJustCreated(data);
            setShowCreate(false);
            setNewName('');
            setNewExpiry(DEFAULT_EXPIRY_DAYS);
            await fetchKeys();
        } catch (e) {
            setError(e instanceof Error ? e.message : 'Create failed');
        } finally {
            setCreating(false);
        }
    };

    const handleRevoke = async (id: number) => {
        if (!confirm('Revoke this key? Calls using it will start to 401.')) return;
        await revokeKey(id);
    };

    // The revoke itself; Mirror confirms inside the key's row instead.
    const revokeKey = async (id: number) => {
        try {
            setError(null);
            const r = await fetch(`${BASE_URL}/v1/auth/api-keys/${id}`, {
                method: 'DELETE',
                credentials: 'include',
            });
            if (!r.ok) {
                throw new Error(`Revoke failed (${r.status})`);
            }
            await fetchKeys();
        } catch (e) {
            setError(e instanceof Error ? e.message : 'Revoke failed');
        }
    };

    const copyToClipboard = async (text: string) => {
        try {
            await navigator.clipboard.writeText(text);
        } catch {
            // Best-effort; older browsers without clipboard API just
            // see the value selectable in the readonly input.
        }
    };

    if (sessionStatus === 'loading') {
        return (
            <main className="flex min-h-screen items-center justify-center bg-black text-white">
                <Icon name="loading" size={32} className="animate-spin" />
            </main>
        );
    }

    if (isMirror && !isTenantUser) {
        return (
            <MirrorAccount
                email={session?.user?.email}
                mirrors={mirrorCount}
                keys={keys}
                loadingKeys={loading}
                error={error}
                justCreated={justCreated}
                onDismissCreated={() => setJustCreated(null)}
                onCreate={async (name, days) => {
                    setNewName(name);
                    setNewExpiry(days);
                    await createKey(name, days);
                }}
                onRevoke={revokeKey}
                onSignOut={async () => {
                    await signOut({ redirect: false });
                    router.push('/');
                }}
                onGuide={() => setMirrorModal('guide')}
                onAbout={() => setMirrorModal('about')}
                onSettings={() => setMirrorModal('settings')}
            >
                {mirrorModal === 'guide' && <GuideModal onClose={() => setMirrorModal(null)} showUploading />}
                {mirrorModal === 'about' && <InfoModal setInfoTriggerd={() => setMirrorModal(null)} />}
                {mirrorModal === 'settings' && <AISettingsModal onClose={() => setMirrorModal(null)} />}
            </MirrorAccount>
        );
    }

    return (
        <main className="min-h-screen bg-black text-white pt-[120px] pb-32 px-6">
            <div className="max-w-3xl mx-auto">
                <h1 className="text-4xl font-bold mb-8">Account</h1>

                {error && (
                    <div className="bg-red-900/20 border border-red-500 rounded-lg p-4 mb-6 flex items-center">
                        <Icon name="close" size={20} className="text-red-400 mr-3" />
                        <span className="text-red-400">{error}</span>
                    </div>
                )}

                {/* Tenant section (ADR-053) — only renders for users
                    provisioned via /v1/auth/tenant-exchange. */}
                {isTenantUser && (
                    <section className="bg-custom-gray-100/20 border border-custom-gray-300 rounded-lg p-6 mb-8">
                        <h2 className="text-xl font-semibold mb-2">Tenant</h2>
                        <p className="text-custom-gray-200 text-sm mb-4">
                            This account was provisioned by an integrating partner via iframe
                            SSO. Your identity is managed on their side; {ACTIVE_BRAND.displayName} only
                            knows the slug and external id below.
                        </p>
                        <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2 text-sm">
                            <dt className="text-custom-gray-200 uppercase text-xs tracking-wider">
                                Slug
                            </dt>
                            <dd className="font-mono text-white">{tenantSlug}</dd>
                            <dt className="text-custom-gray-200 uppercase text-xs tracking-wider">
                                External ID
                            </dt>
                            <dd className="font-mono text-white break-all">
                                {tenantExternalId || '—'}
                            </dd>
                        </dl>
                    </section>
                )}

                {/* The just-created reveal — only shows once after a POST */}
                {justCreated && (
                    <div className="bg-green-900/20 border border-green-500 rounded-lg p-6 mb-8">
                        <h3 className="text-lg font-semibold text-green-300 mb-2">
                            Your new API key — copy it now
                        </h3>
                        <p className="text-white text-sm mb-3">
                            This is the only time the full key will be shown. After you
                            close this banner, you&apos;ll only see the prefix
                            <code className="mx-1 px-1 bg-black/40 rounded">{justCreated.prefix}</code>.
                        </p>
                        <div className="flex gap-2 mb-3">
                            <input
                                readOnly
                                value={justCreated.key}
                                className="flex-1 font-mono text-xs bg-black/40 border border-custom-gray-200 rounded px-3 py-2 text-white"
                                onFocus={(e) => e.currentTarget.select()}
                            />
                            <Button onClick={() => copyToClipboard(justCreated.key)}>
                                Copy
                            </Button>
                        </div>
                        <Button
                            variant="outline"
                            onClick={() => setJustCreated(null)}
                        >
                            I&apos;ve saved it
                        </Button>
                    </div>
                )}

                <section>
                    <div className="flex items-center justify-between mb-4">
                        <div>
                            <h2 className="text-2xl font-semibold">API keys</h2>
                            <p className="text-custom-gray-200 text-sm">
                                Personal keys grant full account access. Use one per integration
                                so you can revoke without affecting the others.
                            </p>
                        </div>
                        {!showCreate && (
                            <Button onClick={() => setShowCreate(true)}>
                                <Icon name="upload" size={16} className="mr-2" />
                                New key
                            </Button>
                        )}
                    </div>

                    {showCreate && (
                        <div className="bg-gray-900/50 border border-custom-gray-200 rounded-lg p-6 mb-6">
                            <h3 className="text-lg font-semibold mb-4">Create API key</h3>
                            <div className="flex flex-col gap-4">
                                <div>
                                    <label className="text-sm">Name</label>
                                    <Input
                                        type="text"
                                        placeholder="e.g. production scripts"
                                        value={newName}
                                        onChange={(e) => setNewName(e.target.value)}
                                    />
                                </div>
                                <div>
                                    <label className="text-sm">Expires in (days)</label>
                                    <div className="flex gap-2 items-center">
                                        <Input
                                            type="number"
                                            value={newExpiry === null ? '' : String(newExpiry)}
                                            onChange={(e) => {
                                                const v = e.target.value;
                                                setNewExpiry(v === '' ? null : Math.max(1, Number(v) || 0));
                                            }}
                                        />
                                        <label className="flex items-center gap-2 text-sm whitespace-nowrap">
                                            <input
                                                type="checkbox"
                                                checked={newExpiry === null}
                                                onChange={(e) =>
                                                    setNewExpiry(e.target.checked ? null : DEFAULT_EXPIRY_DAYS)
                                                }
                                            />
                                            Never expires
                                        </label>
                                    </div>
                                </div>
                                <div className="flex gap-3">
                                    <Button
                                        onClick={handleCreate}
                                        disabled={!newName.trim() || creating}
                                    >
                                        {creating ? 'Creating…' : 'Create'}
                                    </Button>
                                    <Button
                                        variant="outline"
                                        onClick={() => setShowCreate(false)}
                                        disabled={creating}
                                    >
                                        Cancel
                                    </Button>
                                </div>
                            </div>
                        </div>
                    )}

                    {loading ? (
                        <div className="flex items-center gap-3 py-12 text-custom-gray-200">
                            <Icon name="loading" size={20} className="animate-spin" />
                            Loading keys…
                        </div>
                    ) : keys.length === 0 ? (
                        <div className="border-2 border-dashed border-custom-gray-200 rounded-lg py-16 text-center">
                            <p className="text-white text-lg mb-2">No API keys yet</p>
                            <p className="text-custom-gray-200 text-sm">
                                Create one to start using {ACTIVE_BRAND.displayName} programmatically.
                            </p>
                        </div>
                    ) : (
                        <div className="rounded-lg border border-custom-gray-200 overflow-hidden">
                            <table className="w-full text-sm">
                                <thead className="bg-gray-900">
                                    <tr className="text-left">
                                        <th className="px-4 py-2">Name</th>
                                        <th className="px-4 py-2">Prefix</th>
                                        <th className="px-4 py-2">Last used</th>
                                        <th className="px-4 py-2">Expires</th>
                                        <th className="px-4 py-2">Status</th>
                                        <th className="px-4 py-2"></th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {keys.map((k) => {
                                        const isRevoked = !!k.revoked_at;
                                        const isExpired =
                                            k.expires_at !== null &&
                                            new Date(k.expires_at) < new Date();
                                        const status = isRevoked
                                            ? 'revoked'
                                            : isExpired
                                              ? 'expired'
                                              : 'active';
                                        return (
                                            <tr key={k.id} className="border-t border-custom-gray-200">
                                                <td className="px-4 py-2">{k.name}</td>
                                                <td className="px-4 py-2 font-mono text-xs">
                                                    {k.prefix}…
                                                </td>
                                                <td className="px-4 py-2">
                                                    {k.last_used_at
                                                        ? new Date(k.last_used_at).toLocaleString()
                                                        : '—'}
                                                </td>
                                                <td className="px-4 py-2">
                                                    {k.expires_at
                                                        ? new Date(k.expires_at).toLocaleDateString()
                                                        : 'never'}
                                                </td>
                                                <td className="px-4 py-2">
                                                    <span
                                                        className={
                                                            status === 'active'
                                                                ? 'text-green-400'
                                                                : 'text-custom-gray-200'
                                                        }
                                                    >
                                                        {status}
                                                    </span>
                                                </td>
                                                <td className="px-4 py-2">
                                                    {!isRevoked && (
                                                        <button
                                                            onClick={() => handleRevoke(k.id)}
                                                            className="text-red-400 hover:underline"
                                                        >
                                                            revoke
                                                        </button>
                                                    )}
                                                </td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )}

                    <p className="text-xs text-custom-gray-200 mt-3">
                        Send keys as <code>Authorization: Bearer lk_live_…</code> on any
                        protected endpoint. See{' '}
                        <a
                            href="/docs/spec-api-keys"
                            className="underline hover:text-white"
                        >
                            the API key spec
                        </a>{' '}
                        for examples.
                    </p>
                </section>
            </div>
        </main>
    );
}
