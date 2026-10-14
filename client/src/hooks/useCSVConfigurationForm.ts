import React, { useCallback } from 'react';

export interface ConfigurationFormValues {
    name: string;
    embeddingField: string;
    description: string;
    private: boolean;
}

interface UseCSVConfigurationForm {
    values: ConfigurationFormValues;
    errors: Partial<Record<keyof ConfigurationFormValues, string>>;
    handleInputChange: (
        field: keyof ConfigurationFormValues
    ) => (e: React.ChangeEvent<HTMLInputElement>) => void;
    handleSelectChange: (
        field: keyof ConfigurationFormValues,
        callback?: (value: string) => void
    ) => (e: React.ChangeEvent<HTMLSelectElement>) => void;
    handleSwitchChange: (
        field: keyof ConfigurationFormValues
    ) => (e: React.ChangeEvent<HTMLInputElement>) => void;
    handleSubmit: (e: React.FormEvent) => void;
    isValid: boolean;
    _setFieldValue: (
        field: keyof ConfigurationFormValues,
        value: string
    ) => void;
}

interface UseCSVConfigurationFormProps {
    onSubmit: (
        values: Omit<
            ConfigurationFormValues,
            'removeDuplicates' | 'removeIncomplete'
        >
    ) => void;
    initialEmbeddingField?: string;
}

const FORM_VALIDATION_RULES = {
    name: {
        required: {
            validate: (value: string) => value.length > 0,
            message: () => 'Dataset name is required',
        },
    },
    embeddingField: {
        required: {
            validate: (value: string) => value.length > 0,
            message: () => 'Embedding field is required',
        },
    },
    description: {
        required: {
            validate: (value: string) => value.length > 0,
            message: () => 'Description is required',
        },
    },
};

export const useCSVConfigurationForm = ({
    onSubmit,
    initialEmbeddingField = '',
}: UseCSVConfigurationFormProps): UseCSVConfigurationForm => {
    const [values, setValues] = React.useState<ConfigurationFormValues>({
        name: '',
        embeddingField: initialEmbeddingField,
        description: '',
        // Private by default: only admins may publish (server enforces it too).
        private: true,
    });

    const [errors, setErrors] = React.useState<
        Partial<Record<keyof ConfigurationFormValues, string>>
    >({});

    const validateField = (
        field: keyof ConfigurationFormValues,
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
            Record<keyof ConfigurationFormValues, string>
        > = {};

        Object.keys(FORM_VALIDATION_RULES).forEach((field) => {
            const error = validateField(
                field as keyof ConfigurationFormValues,
                values[field as keyof ConfigurationFormValues] as string
            );
            if (error) {
                newErrors[field as keyof ConfigurationFormValues] = error;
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
                embeddingField: values.embeddingField,
                description: values.description,
                private: values.private,
            });
        }
    };

    const handleInputChange =
        (field: keyof ConfigurationFormValues) =>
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
            field: keyof ConfigurationFormValues,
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
        (field: keyof ConfigurationFormValues) =>
            (e: React.ChangeEvent<HTMLInputElement>) => {
                const newValue = e.target.checked;
                setValues((prev) => ({ ...prev, [field]: newValue }));
            },
        [values]
    );

    const _setFieldValue = (
        field: keyof ConfigurationFormValues,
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
