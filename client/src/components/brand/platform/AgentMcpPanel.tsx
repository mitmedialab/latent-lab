import CheckIcon from '@mui/icons-material/Check';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import LaunchIcon from '@mui/icons-material/Launch';
import React, { useEffect, useMemo, useState } from 'react';

import styles from './Landing.module.css';

// The deployment's own origin, read in the browser; until then the config
// shows a relative URL rather than naming any particular deployment.
const DEFAULT_ORIGIN = '';

const buildMcpConfig = (apiUrl: string) =>
    JSON.stringify(
        {
            mcpServers: {
                latentlab: {
                    command: 'python',
                    args: ['-m', 'latentlab.mcp'],
                    env: { LATENTLAB_API_URL: apiUrl },
                },
            },
        },
        null,
        2
    );

interface AgentMcpPanelProps {
    visible: boolean;
}

const AgentMcpPanel: React.FC<AgentMcpPanelProps> = ({ visible }) => {
    const [origin, setOrigin] = useState<string>(DEFAULT_ORIGIN);
    const [copied, setCopied] = useState<string | null>(null);

    useEffect(() => {
        if (typeof window !== 'undefined' && window.location?.origin) {
            setOrigin(window.location.origin.replace(/\/$/, ''));
        }
    }, []);

    const apiUrl = `${origin}/api`;
    const discoveryUrl = `${apiUrl}/`;
    const openApiUrl = `${apiUrl}/openapi.json`;
    const deviceUrl = `${origin}/device`;
    const config = useMemo(() => buildMcpConfig(apiUrl), [apiUrl]);

    const copy = async (key: string, value: string) => {
        try {
            await navigator.clipboard.writeText(value);
            setCopied(key);
            window.setTimeout(
                () => setCopied((c) => (c === key ? null : c)),
                1500
            );
        } catch {
            setCopied(null);
        }
    };

    return (
        <section
            id="audience-panel-agent"
            role="tabpanel"
            aria-labelledby="audience-tab-agent"
            data-audience="agent"
            data-mcp-api-url={apiUrl}
            data-mcp-discovery={discoveryUrl}
            data-mcp-openapi={openApiUrl}
            className={`${styles.agentPanel} ${visible ? '' : styles.agentPanelHidden}`}
        >
            <div className={styles.agentEyebrow}>
                <span
                    className={styles.dot}
                    style={{ background: '#5aa6ff', boxShadow: '0 0 6px #5aa6ff' }}
                />
                For agents · Model Context Protocol
            </div>

            <h2 className={styles.agentHeadline}>
                Drive Latent Lab from any MCP-aware host.
            </h2>

            <p className={styles.agentBody}>
                Drop the config into Claude Code, Claude Desktop, Cline, or the
                Anthropic Agent SDK. The first tool call runs a device-code
                login. After that every <code>latentlab_*</code> tool talks to
                this deployment.
            </p>

            <div className={styles.agentGrid}>
                <div className={styles.agentCodeCol}>
                    <div className={styles.agentCaption}>MCP host config</div>
                    <div className={styles.codeBlock}>
                        <button
                            type="button"
                            className={`${styles.copyBtn} ${
                                copied === 'config' ? styles.copyBtnDone : ''
                            }`}
                            aria-label="Copy MCP host config"
                            onClick={() => copy('config', config)}
                        >
                            {copied === 'config' ? (
                                <CheckIcon fontSize="small" />
                            ) : (
                                <ContentCopyIcon fontSize="small" />
                            )}
                        </button>
                        <pre>{config}</pre>
                    </div>
                </div>

                <div className={styles.agentMetaCol}>
                    <div>
                        <div className={styles.agentCaption}>Install</div>
                        <div className={styles.inlineCode}>
                            <span>pip install latentlab</span>
                            <button
                                type="button"
                                className={`${styles.copyBtn} ${styles.copyBtnInline} ${
                                    copied === 'pip' ? styles.copyBtnDone : ''
                                }`}
                                aria-label="Copy pip install command"
                                onClick={() =>
                                    copy('pip', 'pip install latentlab')
                                }
                            >
                                {copied === 'pip' ? (
                                    <CheckIcon fontSize="small" />
                                ) : (
                                    <ContentCopyIcon fontSize="small" />
                                )}
                            </button>
                        </div>
                    </div>

                    <div>
                        <div className={styles.agentCaption}>
                            This deployment
                        </div>
                        <div className={styles.inlineCode}>
                            <span className={styles.urlValue}>{apiUrl}</span>
                            <button
                                type="button"
                                className={`${styles.copyBtn} ${styles.copyBtnInline} ${
                                    copied === 'api' ? styles.copyBtnDone : ''
                                }`}
                                aria-label="Copy API URL"
                                onClick={() => copy('api', apiUrl)}
                            >
                                {copied === 'api' ? (
                                    <CheckIcon fontSize="small" />
                                ) : (
                                    <ContentCopyIcon fontSize="small" />
                                )}
                            </button>
                        </div>
                    </div>

                    <div>
                        <div className={styles.agentCaption}>References</div>
                        <ul className={styles.agentLinks}>
                            <li>
                                <a
                                    href={discoveryUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                >
                                    Discovery manifest <LaunchIcon fontSize="inherit" />
                                </a>
                            </li>
                            <li>
                                <a
                                    href={openApiUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                >
                                    OpenAPI spec <LaunchIcon fontSize="inherit" />
                                </a>
                            </li>
                            <li>
                                <a
                                    href={deviceUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                >
                                    Device-code login <LaunchIcon fontSize="inherit" />
                                </a>
                            </li>
                            <li>
                                <a
                                    href="https://pypi.org/project/latentlab/"
                                    target="_blank"
                                    rel="noopener noreferrer"
                                >
                                    latentlab on PyPI{' '}
                                    <LaunchIcon fontSize="inherit" />
                                </a>
                            </li>
                        </ul>
                    </div>
                </div>
            </div>
        </section>
    );
};

export default AgentMcpPanel;
