import { notFound } from 'next/navigation';
import { Metadata } from 'next';
import { headers } from 'next/headers';

import api from '@/lib/api';
import Dataset from '@/types/Dataset';
import DataBounds from '@/types/DataBounds';
import Visualization from '@/components/features/visualization';
import { ACTIVE_BRAND } from '@/lib/brand/registry';

// Server-side fetches don't carry the browser's cookies automatically —
// forward the incoming request's cookie header so private datasets pass
// the backend's auth check during SSR.
async function ssrAuthHeaders(): Promise<Record<string, string>> {
    const cookie = (await headers()).get('cookie');
    return cookie ? { cookie } : {};
}

interface DatasetPageProps {
    params: Promise<{ dataset: string }>;
    searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

async function getDataset(slug: string) {
    try {
        // Only block first paint on what the shell + stable coordinate scale
        // need: the dataset record and its bounds. topics + metadata are
        // fetched client-side (see visualization.tsx) so a slow /metadata
        // call no longer gates server-side rendering.
        const t0 = Date.now();
        const authHeaders = await ssrAuthHeaders();
        const [dataset, bounds] = await Promise.all([
            api.get<Dataset>(`/dataset/slug/${slug}`, { headers: authHeaders }),
            api.get<DataBounds>(`/dataset/slug/${slug}/data/bounds`, {
                headers: authHeaders,
            }),
        ]);
        // SSR-blocking cost — shows up in the client container's logs. This
        // await gates first paint, so anything slow here is the first
        // bottleneck to look at.
        console.log(
            `[ssr] dataset+bounds slug=${slug} ${Date.now() - t0}ms ` +
                `(total=${bounds?.total ?? 0}, stream_key=${bounds?.stream_key ?? 'topic'})`
        );

        return {
            dataset,
            bounds,
        };
    } catch (error: any) {
        if (error.status === 404) {
            return null;
        }
        if (error.status === 401) {
            throw new Error('Unauthorized access to private dataset');
        }
        throw error;
    }
}

export async function generateMetadata({
    params,
}: DatasetPageProps): Promise<Metadata> {
    const { dataset: datasetSlug } = await params;

    try {
        const dataset = await api.get<Dataset>(`/dataset/slug/${datasetSlug}`, {
            headers: await ssrAuthHeaders(),
        });

        const product = ACTIVE_BRAND.displayName;
        return {
            title: `${dataset.name} - ${product}`,
            description:
                dataset.description ||
                `Explore the ${dataset.name} dataset on ${product}`,
            openGraph: {
                title: `${dataset.name} - ${product}`,
                description:
                    dataset.description ||
                    `Explore the ${dataset.name} dataset on ${product}`,
                type: 'website',
            },
        };
    } catch (error) {
        return {
            title: `Dataset Not Found - ${ACTIVE_BRAND.displayName}`,
            description: 'The requested dataset could not be found.',
        };
    }
}

export default async function DatasetViz({
    params,
    searchParams,
}: DatasetPageProps) {
    const { dataset: datasetSlug } = await params;
    const resolvedSearchParams = await searchParams;

    // Only the (small) dataset record and its bounds are fetched server-side —
    // enough for the 404/auth check, page metadata, and a stable coordinate
    // scale. The heavy per-point payloads (data, topics, metadata) load
    // client-side in <Visualization> (progressive streaming + React Query) so
    // the SSR/RSC document stays small. Inlining them here serialized the
    // entire point cloud into the streamed HTML, which for large datasets
    // exceeded nginx's upstream read timeout and truncated the response
    // (ERR_INCOMPLETE_CHUNKED_ENCODING).
    const data = await getDataset(datasetSlug);

    if (!data) {
        notFound();
    }

    const { dataset, bounds } = data;

    return (
        <Visualization
            dataset={dataset}
            dataPoints={[]}
            topics={[]}
            metadata={[]}
            bounds={bounds}
            searchParams={resolvedSearchParams}
        />
    );
}
