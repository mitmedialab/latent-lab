import FormattedData from '@/components/Visualization/types/FormattedData';
import { BASE_URL } from '@/constants';
import Dataset from '@/types/Dataset';

export const generateSummary = async (
    dataInView: FormattedData[],
    dataset: Dataset
): Promise<any> => {
    const shuffledDataInView = dataInView.sort(() => 0.5 - Math.random());
    const sampleData = shuffledDataInView.slice(0, 10);
    const ids = sampleData.map((item) => item.id);
    const summary = await summarizeView(ids, dataset);
    return summary;
};

const summarizeView = async (ids: number[], dataset: Dataset): Promise<any> => {
    const response = await fetch(
        BASE_URL + '/dataset/' + dataset.id + '/summarize',
        {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            credentials: 'include',
            body: JSON.stringify({ ids: ids }),
        }
    );

    if (response.ok) {
        const text = await response.json();
        return text;
    } else {
        console.error(`Error: ${response.status} ${response.statusText}`);
        throw new Error(`Error: ${response.status} ${response.statusText}`);
    }
};
