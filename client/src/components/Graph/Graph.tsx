import axios from 'axios';
import React, { useState } from 'react';

import Axis from './Axis';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import styles from './Graph.module.css';
import Word from './Word';
import WordList from './Wordlist';

export interface WordProps {
    text: string;
    x: number;
    y: number;
}

const Graph = () => {
    const [xLeftInputValue, setXLeftInputValue] = useState<string>('salty');
    const [xRightInputValue, setXRightInputValue] = useState<string>('sweet');
    const [yTopInputValue, setYTopInputValue] = useState<string>('healthy');
    const [yBottomInputValue, setYBottomInputValue] =
        useState<string>('unhealthy');

    const initialWords: WordProps[] = [
        {
            text: 'Apple',
            x: 150,
            y: 190,
        },
        {
            text: 'Orange',
            x: 160,
            y: 180,
        },
        {
            text: 'Cucumber',
            x: 60,
            y: 170,
        },
        {
            text: 'Tomato',
            x: 100,
            y: 160,
        },
        {
            text: 'Potato Chip',
            x: 20,
            y: 50,
        },
    ];

    const [words, setWords] = useState<WordProps[]>(initialWords);
    const [embeddingInstruction, setEmbeddingInstruction] = useState<string>(
        'Edit the axis labels and click the button to re-embed the words.'
    );
    const [buttonDisabled, setButtonDisabled] = useState<boolean>(false);

    const handleButtonClick = async () => {
        setEmbeddingInstruction('Embedding your words...');
        setButtonDisabled(true);

        const response = await axios.post('/api/position', {
            xLeft: xLeftInputValue,
            xRight: xRightInputValue,
            yTop: yTopInputValue,
            yBottom: yBottomInputValue,
            words: words.map((word) => word.text),
        });
        // remove white space from the beginning and end of the response data
        response.data = response.data.trim();

        // parse the response data as a JSON object
        const newWords: any = JSON.parse(response.data);

        setWords(newWords);
        setEmbeddingInstruction(
            'Edit the axis labels and click the button to re-embed the words.'
        );
        setButtonDisabled(false);
    };

    return (
        <>
            <main className={styles.main}>
                <input
                    className={styles.xLeft}
                    type="text"
                    value={xLeftInputValue}
                    onChange={(event) => setXLeftInputValue(event.target.value)}
                />
                <input
                    className={styles.xRight}
                    type="text"
                    value={xRightInputValue}
                    onChange={(event) =>
                        setXRightInputValue(event.target.value)
                    }
                />
                <input
                    className={styles.yTop}
                    type="text"
                    value={yTopInputValue}
                    onChange={(event) => setYTopInputValue(event.target.value)}
                />
                <input
                    className={styles.yBottom}
                    type="text"
                    value={yBottomInputValue}
                    onChange={(event) =>
                        setYBottomInputValue(event.target.value)
                    }
                />

                <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 200 200"
                    fill="none"
                    stroke="black"
                    className={styles.svg}
                >
                    <Axis />
                    {words.map((word, index) => (
                        <Word
                            x={word.x}
                            y={word.y}
                            text={word.text}
                            key={index}
                        />
                    ))}
                </svg>

                <div className={styles.title}>
                    <div className={styles.header}>{ACTIVE_BRAND.displayName}</div>
                    <div className={styles.subheader}>Graph Experiment</div>
                    <WordList words={words} setWords={setWords} />
                </div>

                <div className={styles.embeddingContainer}>
                    <div className={styles.instructions}>
                        {embeddingInstruction}
                    </div>
                    <button
                        className={`${styles.getEmbeddings} ${
                            buttonDisabled ? styles.buttonDisabled : ''
                        }`}
                        disabled={buttonDisabled}
                        onClick={handleButtonClick}
                    >
                        Display Words
                    </button>
                </div>
            </main>
            ;
        </>
    );
};

export default Graph;
