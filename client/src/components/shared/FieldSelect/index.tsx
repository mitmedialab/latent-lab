import styles from './FieldSelect.module.css';

interface FieldSelectProps {
    field: string;
    setField: (field: string) => void;
    allFields: string[];
    noneField?: boolean;
    selectField?: boolean;
}

export default function FieldSelect({
    field,
    setField,
    allFields,
    noneField = false,
    selectField = false,
}: FieldSelectProps) {
    return (
        <select
            className={styles.select}
            value={field}
            onChange={(e) => setField(e.target.value)}
        >
            {noneField && (
                <option key="none" value="">
                    None
                </option>
            )}
            {selectField && (
                <option key="select" value="">
                    Select a field
                </option>
            )}
            {allFields.map((field) => (
                <option key={field} value={field}>
                    {field}
                </option>
            ))}
        </select>
    );
}
