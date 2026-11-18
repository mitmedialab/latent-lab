import { useState } from 'react';
import { signIn } from 'next-auth/react';
import Link from 'next/link';
import styles from './LoginModal.module.css';
import { BASE_URL } from '@/constants';
import { ACTIVE_BRAND } from '@/lib/brand/registry';
import MirrorSignIn from '@/components/brand/mirror/SignIn';
import FilescapeSignIn from '@/components/brand/filescape/SignIn';

export default function LoginModal({
    handleCloseClick,
    setLoginModalTriggered,
    homePageLogin,
    datasetID,
}) {
    const [isSignup, setIsSignup] = useState(false);
    const [confirmPassword, setConfirmPassword] = useState('');
    const [loginError, setLoginError] = useState('');
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [username, setUsername] = useState('');
    const [fullName, setFullName] = useState('');
    const [isLoading, setIsLoading] = useState(false);

    const handleLoginSubmit = async (event) => {
        event.preventDefault();
        setIsLoading(true);
        setLoginError('');

        try {
            const result = await signIn('credentials', {
                redirect: false,
                email,
                password,
            });

            if (result?.error) {
                setLoginError('Invalid email or password');
                console.error('Login failed:', result.error);
            } else {
                console.log('Login successful');
                setLoginModalTriggered(false);
            }
        } catch (error) {
            setLoginError('An error occurred during login');
            console.error('Login error:', error);
        } finally {
            setIsLoading(false);
        }
    };

    const handleSignupSubmit = async (event) => {
        event.preventDefault();

        if (password !== confirmPassword) {
            setLoginError('Passwords do not match!');
            return;
        }

        if (password.length < 8) {
            setLoginError('Password must be at least 8 characters long');
            return;
        }

        setIsLoading(true);
        setLoginError('');

        try {
            // Make a request to your registration endpoint
            const response = await fetch(`${BASE_URL}/v1/auth/register`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    email,
                    password,
                    username: username || undefined, // Only send if not empty
                    full_name: fullName || undefined // Only send if not empty
                }),
            });

            if (response.ok) {
                // If registration is successful, automatically sign in
                const result = await signIn('credentials', {
                    redirect: false,
                    email,
                    password,
                });

                if (result?.error) {
                    setLoginError('Registration successful, but login failed');
                } else {
                    setLoginModalTriggered(false);
                }
            } else {
                const errorData = await response.json();
                setLoginError(errorData.detail || 'Registration failed');
            }
        } catch (error) {
            setLoginError('An error occurred during registration');
            console.error('Registration error:', error);
        } finally {
            setIsLoading(false);
        }
    };

    // Algorithmic Mirror opens its own sign-in screen (mirror-design/
    // mirror-signin.html) over the page, with the same requests.
    if (ACTIVE_BRAND.slug === 'mirror') {
        return (
            <MirrorSignIn
                overlay
                allowSignUp={!!homePageLogin}
                onClose={homePageLogin ? handleCloseClick : undefined}
                onSignedIn={() => setLoginModalTriggered(false)}
            />
        );
    }

    // filescape: its own card (the New Landscape sheet's voice) over a light
    // scrim, with the same requests.
    if (ACTIVE_BRAND.slug === 'filescape') {
        return (
            <FilescapeSignIn
                overlay
                allowSignUp={!!homePageLogin}
                onClose={homePageLogin ? handleCloseClick : undefined}
                onSignedIn={() => setLoginModalTriggered(false)}
            />
        );
    }

    return (
        <div className={styles.modalBackground}>
            <div className={styles.modalContent}>
                {homePageLogin && (
                    <button
                        className={styles.closeButton}
                        onClick={handleCloseClick}
                    >
                        &times;
                    </button>
                )}
                {isSignup && homePageLogin ? (
                    <div>
                        <h2>Sign Up</h2>
                        <form onSubmit={handleSignupSubmit}>
                            <label>Email:</label>
                            <input
                                type="email"
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
                                required
                            />
                            <label>Password:</label>
                            <input
                                type="password"
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                required
                            />
                            <small className={styles.hint}>Password must be at least 8 characters</small>
                            <label>Confirm Password:</label>
                            <input
                                type="password"
                                value={confirmPassword}
                                onChange={(e) =>
                                    setConfirmPassword(e.target.value)
                                }
                                required
                            />
                            <button type="submit" disabled={isLoading}>
                                {isLoading ? 'Signing up...' : 'Sign Up'}
                            </button>
                        </form>
                        {loginError && (
                            <p className={styles.error}>{loginError}</p>
                        )}
                        <p>
                            Already have an account?{' '}
                            <span
                                className={styles.link}
                                onClick={() => setIsSignup(false)}
                            >
                                Log In
                            </span>
                        </p>
                    </div>
                ) : (
                    <div>
                        <h2>Log In</h2>
                        <form onSubmit={handleLoginSubmit}>
                            <label>Email:</label>
                            <input
                                type="email"
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
                                required
                            />
                            <label>Password:</label>
                            <input
                                type="password"
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                required
                            />
                            <button type="submit" disabled={isLoading}>
                                {isLoading ? 'Logging in...' : 'Log In'}
                            </button>
                        </form>
                        {loginError && (
                            <p className={styles.error}>{loginError}</p>
                        )}
                        <p>
                            <Link
                                href="/forgot-password"
                                className={styles.link}
                            >
                                Forgot password?
                            </Link>
                        </p>
                        {homePageLogin && (
                            <p>
                                Don&apos;t have an account?{' '}
                                <span
                                    className={styles.link}
                                    onClick={() => {
                                        setIsSignup(true);
                                        setLoginError('');
                                    }}
                                >
                                    Sign Up
                                </span>
                            </p>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
}
