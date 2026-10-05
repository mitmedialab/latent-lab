'use client';

import { useEffect, useRef, useState } from 'react';
import { FaCheck, FaPencil, FaXmark } from 'react-icons/fa6';

import styles from '@/styles/Home.module.css';

// Mirrors DATASET_NAME_MAX_LENGTH on the server (PATCH /dataset/{id}/name).
export const DATASET_NAME_MAX_LENGTH = 255;

interface DatasetTileNameProps {
    name: string;
    // Owners get the pencil button; everyone else just sees the name.
    canEdit: boolean;
    // Persist the new (already trimmed, non-empty) name. Resolve on
    // success; reject with an Error whose message is shown inline.
    onRename: (name: string) => Promise<void>;
    // Tells the tile that an editor is open so a click on it must not
    // navigate to the map.
    onEditingChange?: (editing: boolean) => void;
}

/**
 * The dataset name on a home-screen tile, with the owner's inline rename
 * editor: a pencil-in-circle button next to the name swaps it for a text
 * input with save (Enter / check) and cancel (Escape / cross). The parent
 * owns the network call and the optimistic list update; this component
 * owns the edit state, validation and error display.
 */
export default function DatasetTileName({
    name,
    canEdit,
    onRename,
    onEditingChange,
}: DatasetTileNameProps) {
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState(name);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const inputRef = useRef<HTMLInputElement>(null);
    const mountedRef = useRef(true);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
        };
    }, []);

    useEffect(() => {
        onEditingChange?.(editing);
    }, [editing, onEditingChange]);

    useEffect(() => {
        if (editing) {
            inputRef.current?.focus();
            inputRef.current?.select();
        }
    }, [editing]);

    const stop = (event: React.SyntheticEvent) => {
        // The whole tile is a link to the map; nothing in the editor may
        // bubble up to it.
        event.stopPropagation();
    };

    const startEditing = (event: React.MouseEvent) => {
        stop(event);
        setDraft(name);
        setError(null);
        setEditing(true);
    };

    const cancel = () => {
        setEditing(false);
        setError(null);
        setDraft(name);
    };

    const commit = async () => {
        if (saving) return;
        const next = draft.split(/\s+/).filter(Boolean).join(' ');
        if (!next) {
            setError('Name cannot be empty.');
            return;
        }
        if (next.length > DATASET_NAME_MAX_LENGTH) {
            setError(
                `Name must be at most ${DATASET_NAME_MAX_LENGTH} characters.`
            );
            return;
        }
        if (next === name) {
            cancel();
            return;
        }
        setSaving(true);
        setError(null);
        try {
            await onRename(next);
            if (!mountedRef.current) return;
            setEditing(false);
        } catch (err) {
            if (!mountedRef.current) return;
            setError(
                err instanceof Error && err.message
                    ? err.message
                    : 'Could not rename the dataset.'
            );
        } finally {
            if (mountedRef.current) setSaving(false);
        }
    };

    if (!editing) {
        return (
            <div className={styles.tileNameRow}>
                <div className={styles.tileName}>{name}</div>
                {canEdit && (
                    <button
                        type="button"
                        className={`${styles.tileActionButton} ${styles.editButton}`}
                        onClick={startEditing}
                        title="Rename this dataset"
                        aria-label={`Rename ${name}`}
                    >
                        <FaPencil />
                    </button>
                )}
            </div>
        );
    }

    return (
        <form
            className={styles.renameForm}
            onClick={stop}
            onSubmit={(event) => {
                event.preventDefault();
                stop(event);
                commit();
            }}
        >
            <input
                ref={inputRef}
                className={styles.renameInput}
                value={draft}
                maxLength={DATASET_NAME_MAX_LENGTH}
                disabled={saving}
                aria-label="Dataset name"
                aria-invalid={error ? true : undefined}
                onChange={(event) => {
                    setDraft(event.target.value);
                    if (error) setError(null);
                }}
                onKeyDown={(event) => {
                    if (event.key === 'Escape') {
                        event.preventDefault();
                        stop(event);
                        cancel();
                    }
                }}
            />
            <div className={styles.renameActions}>
                <button
                    type="submit"
                    className={`${styles.tileActionButton} ${styles.renameSave}`}
                    disabled={saving}
                    title="Save name"
                    aria-label="Save name"
                >
                    <FaCheck />
                </button>
                <button
                    type="button"
                    className={`${styles.tileActionButton} ${styles.renameCancel}`}
                    onClick={(event) => {
                        stop(event);
                        cancel();
                    }}
                    disabled={saving}
                    title="Cancel"
                    aria-label="Cancel renaming"
                >
                    <FaXmark />
                </button>
            </div>
            {(error || saving) && (
                <div
                    className={error ? styles.renameError : styles.renameStatus}
                    role={error ? 'alert' : 'status'}
                >
                    {error ?? 'Saving…'}
                </div>
            )}
        </form>
    );
}
