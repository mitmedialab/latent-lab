import React, { useCallback } from 'react';

export interface FilesConfigurationFormValues {
    name: string;
    description: string;
    private: boolean;
}

interface UseFilesConfigurationForm {
    values: FilesConfigurationFormValues;
    errors: Partial<Record<keyof FilesConfigurationFormValues, string>>;
    handleInputChange: (
        field: keyof FilesConfigurationFormValues
    ) => (e: React.ChangeEvent<HTMLInputElement>) => void;
    handleSelectChange: (
        field: keyof FilesConfigurationFormValues,
        callback?: (value: string) => void
    ) => (e: React.ChangeEvent<HTMLSelectElement>) => void;
    handleSwitchChange: (
        field: keyof FilesConfigurationFormValues
    ) => (e: React.ChangeEvent<HTMLInputElement>) => void;
    handleSubmit: (e: React.FormEvent) => void;
    isValid: boolean;
    _setFieldValue: (
        field: keyof FilesConfigurationFormValues,
        value: string
    ) => void;
}

interface UseFilesConfigurationFormProps {
    onSubmit: (values: FilesConfigurationFormValues) => void;
}

const FORM_VALIDATION_RULES = {
    name: {
        required: {
            validate: (value: string) => value.length > 0,
            message: () => 'Dataset name is required',
        },
    },
    description: {
        required: {
            validate: (value: string) => value.length > 0,
            message: () => 'Description is required',
        },
    },
};

export const useFilesConfigurationForm = ({
    onSubmit,
}: UseFilesConfigurationFormProps): UseFilesConfigurationForm => {
    const [values, setValues] = React.useState<FilesConfigurationFormValues>({
        name: '',
        description: '',
        // Private by default: only admins may publish (server enforces it too).
        private: true,
    });

    const [errors, setErrors] = React.useState<
        Partial<Record<keyof FilesConfigurationFormValues, string>>
    >({});

    const validateField = (
        field: keyof FilesConfigurationFormValues,
        value: string
    ) => {
        const fieldRules =
            FORM_VALIDATION_RULES[field as keyof typeof FORM_VALIDATION_RULES];
        if (!fieldRules) return '';

        for (const [_, rule] of Object.entries(fieldRules)) {
            if (!rule.validate(value)) {
                return rule.message();
            }
        }

        return '';
    };

    const validateAllFields = () => {
        const newErrors: Partial<
            Record<keyof FilesConfigurationFormValues, string>
        > = {};

        Object.keys(FORM_VALIDATION_RULES).forEach((field) => {
            const error = validateField(
                field as keyof FilesConfigurationFormValues,
                values[field as keyof FilesConfigurationFormValues] as string
            );
            if (error) {
                newErrors[field as keyof FilesConfigurationFormValues] = error;
            }
        });

        setErrors(newErrors);
        return Object.keys(newErrors).length === 0;
    };

    const handleSubmit = (e: React.FormEvent) => {
        e.preventDefault();

        if (validateAllFields()) {
            onSubmit({
                name: values.name,
                description: values.description,
                private: values.private,
            });
        }
    };

    const handleInputChange =
        (field: keyof FilesConfigurationFormValues) =>
        (e: React.ChangeEvent<HTMLInputElement>) => {
            const newValue = e.target.value;
            setValues((prev) => ({ ...prev, [field]: newValue }));

            if (values[field] !== newValue) {
                setErrors((prev) => ({
                    ...prev,
                    [field]: '',
                }));
            }
        };

    const handleSelectChange =
        (
            field: keyof FilesConfigurationFormValues,
            callback?: (value: string) => void
        ) =>
        (e: React.ChangeEvent<HTMLSelectElement>) => {
            const newValue = e.target.value;
            setValues((prev) => ({ ...prev, [field]: newValue }));

            if (values[field] !== newValue) {
                setErrors((prev) => ({
                    ...prev,
                    [field]: '',
                }));

                if (callback) {
                    callback(newValue);
                }
            }
        };

    const handleSwitchChange = useCallback(
        (field: keyof FilesConfigurationFormValues) =>
            (e: React.ChangeEvent<HTMLInputElement>) => {
                const newValue = e.target.checked;
                setValues((prev) => ({ ...prev, [field]: newValue }));
            },
        [values]
    );

    const _setFieldValue = (
        field: keyof FilesConfigurationFormValues,
        value: string
    ) => {
        setValues((prev) => ({ ...prev, [field]: value }));
    };

    const isValid = Object.values(errors).every((error) => !error);

    return {
        values,
        errors,
        handleInputChange,
        handleSelectChange,
        handleSwitchChange,
        handleSubmit,
        isValid,
        _setFieldValue,
    };
};
