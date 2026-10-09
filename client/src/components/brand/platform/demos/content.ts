/**
 * The three investigation demos' data, from the design handoff's
 * `screen-research-demos.jsx` — the Media Lab landmass as it appears in the
 * original recordings, the label sets, project chips and every copy string.
 * Used verbatim by `EngineDemos.tsx`.
 */

export const LL_DEMO_W = 1100;
export const LL_DEMO_H = 688;

/** The landmass: [x, y, r (fraction of H), era 0..1, palette index]. */
export const LL_MAP: Array<[number, number, number, number, number]> = [
    [0.52, 0.11, 0.045, 0.85, 4], [0.49, 0.2, 0.085, 0.8, 7], [0.3, 0.25, 0.1, 0.35, 3], [0.81, 0.27, 0.08, 0.8, 4],
    [0.69, 0.19, 0.055, 0.7, 6], [0.49, 0.38, 0.11, 0.6, 2], [0.73, 0.39, 0.11, 0.9, 5], [0.27, 0.45, 0.1, 0.3, 1],
    [0.49, 0.5, 0.1, 0.65, 0], [0.63, 0.6, 0.1, 0.7, 3], [0.27, 0.65, 0.1, 0.5, 6], [0.47, 0.72, 0.08, 0.55, 4],
    [0.8, 0.69, 0.065, 0.75, 1], [0.68, 0.77, 0.08, 0.6, 7], [0.23, 0.76, 0.09, 0.45, 5], [0.46, 0.84, 0.055, 0.5, 2],
    [0.47, 0.94, 0.038, 0.4, 3], [0.1, 0.33, 0.032, 0.25, 1], [0.12, 0.43, 0.032, 0.25, 1], [0.4, 0.3, 0.08, 0.5, 0],
    [0.6, 0.28, 0.08, 0.7, 6], [0.38, 0.6, 0.08, 0.45, 7], [0.86, 0.5, 0.07, 0.85, 2], [0.15, 0.6, 0.06, 0.4, 4],
];
export const LL_MAP_LEVELS = [0.05, 0.08, 0.12, 0.17, 0.23, 0.3, 0.38, 0.47, 0.57, 0.68, 0.8, 0.95, 1.1, 1.3];

/** Labels: [text, x, y, small?]. */
export type LabelRow = [string, number, number, 1?];
export const LL_LABELS: Record<'base' | 'early' | 'recent' | 'ai', LabelRow[]> = {
    base: [['Blockchain', 0.49, 0.19], ['Urban Planning', 0.3, 0.25], ['Ethics', 0.81, 0.27], ['Differential Privacy', 0.69, 0.2, 1], ['Data Visualization', 0.49, 0.39], ['Artificial Intelligence', 0.73, 0.38], ['Programming', 0.27, 0.46], ['Innovation', 0.28, 0.34], ['Augmented Reality', 0.47, 0.49], ['Virtual Reality', 0.51, 0.53], ['Wearable technology', 0.63, 0.62], ['Digital Fabrication', 0.25, 0.64], ['3D printing', 0.3, 0.68], ['Computational Photography', 0.47, 0.74, 1], ['Sleep tracking', 0.8, 0.7, 1], ['Physiological signals', 0.68, 0.78], ['Synthetic Biology', 0.23, 0.77], ['Prosthetics', 0.46, 0.86], ['Biomechanics', 0.47, 0.95]],
    early: [['Tourism', 0.24, 0.25], ['Online Community', 0.17, 0.44], ['Voting Systems', 0.5, 0.21, 1], ['Cooperation', 0.53, 0.26, 1], ['Electronic Commerce', 0.52, 0.31], ['Social Networks', 0.47, 0.35], ['Empathy', 0.68, 0.35], ['Physical Computing', 0.38, 0.52], ['Internet of Things', 0.46, 0.55], ['Music composition', 0.6, 0.5], ['Genetic Engineering', 0.21, 0.72, 1], ['Quantum Computing', 0.37, 0.78], ['Physiological signals', 0.64, 0.78], ['Prosthetics', 0.46, 0.86], ['Biomechanics', 0.47, 0.95]],
    recent: [['Creative Learning', 0.18, 0.3], ['Big Data', 0.42, 0.3, 1], ['natural language processing', 0.66, 0.3, 1], ['Neural Networks', 0.7, 0.25, 1], ['Future Technology', 0.35, 0.37], ['Social Robotics', 0.84, 0.36], ['Human-Robot Interaction', 0.79, 0.41], ['Sustainability', 0.26, 0.42], ['Deep Learning', 0.62, 0.44], ['Wellbeing', 0.82, 0.52], ['Space exploration', 0.3, 0.56], ['Brain-Computer Interface', 0.72, 0.6], ['Biotechnology', 0.24, 0.72, 1], ['Additive manufacturing', 0.34, 0.73, 1], ['spectrometer design', 0.5, 0.7, 1], ['Prosthetics', 0.46, 0.86], ['Prosthetic sockets', 0.46, 0.95]],
    ai: [['Natural Language Processing', 0.78, 0.33], ['Artificial Intelligence', 0.76, 0.37], ['Machine Learning', 0.72, 0.4], ['Speech Recognition', 0.74, 0.44], ['Computer Vision', 0.62, 0.46], ['Robotics', 0.66, 0.5], ['Audio Processing', 0.68, 0.55], ['Privacy Protection', 0.76, 0.28], ['Personal finance', 0.69, 0.24], ['Social Interaction', 0.67, 0.42], ['Personalized Learning', 0.66, 0.36], ['Chess', 0.71, 0.31, 1], ['Neural Networks', 0.82, 0.26, 1], ['User experience', 0.73, 0.47, 1], ['Child development', 0.89, 0.38], ['Autism', 0.8, 0.53], ['Music Technology', 0.78, 0.56, 1], ['Non-verbal communication', 0.64, 0.4, 1], ['Educational technology', 0.62, 0.3, 1], ['Text Analysis', 0.72, 0.27, 1]],
};

/** Project chips returned for the synthesis query: [text, x, y, palette index]. */
export const LL_CHIPS: Array<[string, number, number, number]> = [['Affective Mirror', 0.5, 0.52, 0], ['Intentional Inference of Emotions', 0.66, 0.6, 4], ['Affect in Speech', 0.44, 0.42, 4], ['Affective-Cognitive Learning', 0.42, 0.5, 0], ['Image Sentiment', 0.5, 0.46, 0], ['Affective Networks', 0.57, 0.45, 2], ['Empathetic behaviors', 0.7, 0.67, 0], ['Moral Sensors', 0.4, 0.62, 0], ['Online Emotion Recognition', 0.6, 0.69, 0], ['Mouse-Behavior Analysis', 0.52, 0.72, 0], ['Posture Recognition', 0.61, 0.76, 0], ['Deep Listening', 0.77, 0.71, 4]];
export const LL_GEN_AT: [number, number] = [0.58, 0.57];

export const LL_SUMMARY = 'Research projects include stress detection during driving using physiological signals, haptic feedback for interacting with virtual objects, PCB design for new audiences, mapping protein-protein interactions, bioengineering solutions for clinical problems, continuous dream creation, human interaction with space, and quantifying the impact of artisanal gold mining in Ghana.';
export const LL_SUMMARY_Q = 'Research projects include an affective mirror that responds to a person’s emotional state in real time, emotion recognition modeled as goal-directed inference, affect detection in speech and posture, and sensors for empathy and moral reasoning.';
export const LL_GROUPS: Array<[string, number]> = [['biomechatronics', 3], ['responsive-environments', 4], ['object-based-media', 5], ['synthetic-neurobiology', 2], ['civic-media', 1], ['affective-computing', 0]];
export const LL_QUERY = 'makeup that detects emotion';

export interface Selection {
    title: string;
    text: string;
    tag: string;
    ci: number;
    grad: string;
}
export const LL_SEL_A: Selection = { title: 'Affective Mirror', text: 'A fully automated system that responds to a person’s affective state in real time, detecting cues through facial-feature and posture tracking and mirroring them back to build rapport.', tag: 'affective-computing', ci: 0, grad: 'linear-gradient(135deg, #2a1f3d, #5d2c5a, #3d1f44)' };
export const LL_SEL_B: Selection = { title: 'Intentional Inference of Emotions', text: 'Emotion recognition modeled as a goal-directed process.', tag: 'personal-robots', ci: 4, grad: 'linear-gradient(135deg, #1f3d33, #2c5d4a, #1f443a)' };
export const LL_GEN = { title: 'Building an Intelligent Emotion Recognition System for Rapport-Building', text: 'Develop a fully automated system that intelligently responds to a person’s affective state in real time. Combining a facial-feature tracker with goal-directed inference of emotion, the system detects cues such as interest, boredom, frustration, or confusion and responds with matching affect and posture to build rapport between agent and learner.' };

/** The primary dataset of the recordings. */
export const LL_DATASET = { title: 'MIT Media Lab Projects', items: 3858 };
