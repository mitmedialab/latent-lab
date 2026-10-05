'use server';

import { BASE_URL } from '@/constants';
import Dataset from '@/types/Dataset';
import { cookies } from 'next/headers';

export async function fetchInitialDatasets(): Promise<Array<Dataset>> {
    try {
        // Add timeout to prevent hanging
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 10000); // 10 second timeout

        const response = await fetch(`${BASE_URL}/dataset`, {
            headers: {
                'Content-Type': 'application/json',
                Cookie: cookies().toString(),
            },
            next: { revalidate: 60 },
            signal: controller.signal,
        });

        clearTimeout(timeoutId);

        if (!response.ok) {
            throw new Error(`Failed to fetch datasets: ${response.status}`);
        }

        const allDatasets = await response.json();
        return allDatasets.filter((dataset) => dataset.public);
    } catch (error) {
        if (error instanceof Error && error.name === 'AbortError') {
            console.error('Error fetching datasets: Request timeout');
        } else {
            console.error('Error fetching datasets:', error);
        }
        return [];
    }
}
