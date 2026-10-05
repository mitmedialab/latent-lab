import React, { useEffect, useRef } from 'react';

import styles from './TopographicAnimation.module.css';

const TopographicAnimation = () => {
    const svgRef = useRef<SVGSVGElement>(null);

    const generateRandomNumber = (min = 0, max = 100) => {
        return Math.floor(Math.random() * (max - min + 1)) + min;
    };

    const generateRandomPath = () => {
        const startX = generateRandomNumber(100, 700);
        const startY = generateRandomNumber(100, 700);
        const moveTo = `M${startX},${startY}`;
        const pathData = [moveTo];
        let currentX = startX;
        let currentY = startY;

        for (let i = 0; i < 10; i++) {
            const controlPoint1X = currentX + generateRandomNumber(-50, 50);
            const controlPoint1Y = currentY + generateRandomNumber(-50, 50);
            const controlPoint2X =
                controlPoint1X + generateRandomNumber(-50, 50);
            const controlPoint2Y =
                controlPoint1Y + generateRandomNumber(-50, 50);
            currentX = controlPoint2X + generateRandomNumber(-50, 50);
            currentY = controlPoint2Y + generateRandomNumber(-50, 50);
            const curve = `C${controlPoint1X},${controlPoint1Y} ${controlPoint2X},${controlPoint2Y} ${currentX},${currentY}`;
            pathData.push(curve);
        }

        return pathData.join(' ');
    };

    useEffect(() => {
        const paths = svgRef.current?.querySelectorAll('path') || [];
        const totalPath = paths.length;

        setTimeout(() => {
            for (let i = 0; i < 30; i++) {
                const aux = 400 * i;
                setTimeout(() => {
                    paths[generateRandomNumber(0, totalPath)].classList.add(
                        'alt'
                    );
                }, aux);
            }
        }, 6000);
    }, []);

    return (
        <div className={styles.svgBox}>
            <svg
                ref={svgRef}
                className={styles.svgBoxContent}
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 768 768"
            >
                {[...Array(20)].map((_, i) => (
                    <path
                        key={i}
                        className={styles.b}
                        d={generateRandomPath()}
                        style={{ stroke: 'lightgray', fill: 'none' }}
                    />
                ))}
            </svg>
        </div>
    );
};

export default TopographicAnimation;
