import { BASE_URL } from '@/constants';
import Dataset from '@/types/Dataset';
import FullData from '@/types/FullData';
import GeneratedIdea from '@/types/GeneratedIdea';

export function buildPrompt(
    generationRecipe: Array<FullData>,
    selectedDataset: Dataset,
    considerationDict: Map<string, string>
): string {
    const descriptionType = selectedDataset.description;

    let prompt = 'Generate a new ' + descriptionType + ' considering the ';

    let proj_count = 1;
    for (const ingredient of generationRecipe) {
        const consideration = considerationDict.get(ingredient.title);
        prompt += consideration + ' of Description ' + proj_count + ', ';
        proj_count++;
    }

    prompt +=
        '. Generate a title for the new ' +
        descriptionType +
        ' description. \n';
    proj_count = 1;
    for (const ingredient of generationRecipe) {
        prompt +=
            "'Description " +
            proj_count +
            "': '" +
            //Take first 500 words of description for context of GPT 4 window
            (ingredient.text || '').split(' ').slice(0, 500).join(' ');
        +"'\n";
        proj_count++;
    }

    return prompt;
}

export function generateNewIdea(
    prompt: string,
    selectedDataset: Dataset,
    considerationDict: Map<string, string>,
    setGeneratedProject: (val: GeneratedIdea) => void,
    setGenerationLoading: (val: boolean) => void,
    generatedProjects: Array<GeneratedIdea>,
    setGeneratedProjects: (val: Array<GeneratedIdea>) => void
) {
    setGenerationLoading(true);

    getGeneratedIdea(
        prompt,
        selectedDataset,
        considerationDict,
        setGeneratedProject,
        setGenerationLoading,
        generatedProjects,
        setGeneratedProjects
    );
}

async function getGeneratedIdea(
    prompt: string,
    selectedDataset: Dataset,
    considerationDict: Map<string, string>,
    setGeneratedProject: (val: GeneratedIdea) => void,
    setGenerationLoading: (val: boolean) => void,
    generatedProjects: Array<GeneratedIdea>,
    setGeneratedProjects: (val: Array<GeneratedIdea>) => void
) {
    fetch(BASE_URL + '/dataset/' + selectedDataset.id + '/generate', {
        method: 'POST',
        // The route is gated on dataset read access: send the session
        // cookie cross-origin too (dev stack, desktop app).
        credentials: 'include',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify({ prompt: prompt }),
    })
        .then((response) => {
            if (response.ok) {
                response.json().then((json) => {
                    // Backend now returns the JSON object directly, no need to parse or access array
                    const parsed_JSON = json;

                    const generatedIdea: GeneratedIdea = {
                        considerationDict: considerationDict,
                        prompt: prompt,
                        ...parsed_JSON,
                    };
                    setGeneratedProject(generatedIdea);
                    setGenerationLoading(false);
                    setGeneratedProjects([...generatedProjects, generatedIdea]);
                });
            } else {
                console.error(
                    `Error: ${response.status} ${response.statusText}`
                );
                setGenerationLoading(false);
            }
        })
        .catch((error) => {
            console.error('Network error:', error);
            setGenerationLoading(false);
        });
}

export const colorArrayToString = (colorArray: Uint8Array | undefined) => {
    if (!colorArray) {
        return 'rgb(0,0,0)';
    }
    const colorString = colorArray.join(',');
    return `rgb(${colorString})`;
};

export const stringToTitleCase = (str: string) => {
    if (!str) return '';
    return str
        .split(' ')
        .filter((word) => word.length > 0)
        .map((word) => {
            return word[0].toUpperCase() + word.substring(1);
        })
        .join(' ');
};
