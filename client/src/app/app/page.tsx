import HomeApp from '@/components/HomeApp';
import { fetchInitialDatasets } from './actions';

export const dynamic = 'force-dynamic';

export default async function Home() {
    const initialDatasets = await fetchInitialDatasets();
    
    return <HomeApp initialDatasets={initialDatasets} />;
}
