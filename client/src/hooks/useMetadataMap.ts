import { useMemo } from 'react';

/**
 * Converts the field-oriented metadata API response into a per-object map.
 *
 * API returns: [{ name: "genre", values: [{object_id: 1, value: "rock"}, ...] }, ...]
 * This hook returns: Map<objectId, { genre: "rock", year: 2020, ... }>
 */
export function useMetadataMap(metadata: any[]): Map<number, any> {
    const metadataMap = useMemo(() => {
        const map = new Map<number, any>();
        if (!metadata || metadata.length === 0) return map;

        // Field-oriented format: each entry has { name, values: [{object_id, value}] }
        if (metadata[0]?.name !== undefined && Array.isArray(metadata[0]?.values)) {
            for (const field of metadata) {
                const fieldName = field.name;
                if (!field.values) continue;
                for (const entry of field.values) {
                    const objectId = entry.object_id;
                    if (objectId === undefined) continue;
                    if (!map.has(objectId)) {
                        map.set(objectId, {});
                    }
                    map.get(objectId)[fieldName] = entry.value;
                }
            }
        } else {
            // Row-oriented fallback
            metadata.forEach((obj) => {
                if (obj.object_id !== undefined) {
                    map.set(obj.object_id, obj);
                }
            });
        }

        return map;
    }, [metadata]);

    return metadataMap;
}
