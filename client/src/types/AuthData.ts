export default interface AuthData {
    userLoggedIn: boolean;
    setUserLoggedIn: (value: boolean) => void;
    userEmail: string;
    setUserEmail: (value: string) => void;
    userPassword: string;
    setUserPassword: (value: string) => void;
}
