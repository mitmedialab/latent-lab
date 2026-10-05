import React from 'react';

interface SheetUploadFormValues {
  sheetUrl: string;
  sheetName: string;
}

interface UseSheetUploadForm {
  values: SheetUploadFormValues;
  errors: Partial<Record<keyof SheetUploadFormValues, string>>;
  handleOnFieldChange: (
    field: keyof SheetUploadFormValues
  ) => (e: React.ChangeEvent<HTMLInputElement>) => void;
  handleSubmit: (e: React.FormEvent) => void;
  isValid: boolean;
}

interface UseSheetUploadFormProps {
  onSheetUpload: (values: SheetUploadFormValues) => void;
}

const SHEET_FORM_VALIDATION_RULES = {
  sheetUrl: {
    required: {
      validate: (value: string) => value.length > 0,
      message: () => 'Sheet URL is required',
    },
    validUrl: {
      validate: (value: string) =>
        value.includes('docs.google.com/spreadsheets'),
      message: () => 'Please enter a valid Google Sheets URL',
    },
  },
  sheetName: {
    required: {
      validate: (value: string) => value.length > 0,
      message: () => 'Sheet name is required',
    },
  },
};

export const useSheetUploadForm = ({
  onSheetUpload,
}: UseSheetUploadFormProps): UseSheetUploadForm => {
  const [values, setValues] = React.useState<SheetUploadFormValues>({
    sheetUrl: '',
    sheetName: '',
  });
  const [errors, setErrors] = React.useState<
    Partial<Record<keyof SheetUploadFormValues, string>>
  >({});

  const validateField = (field: keyof SheetUploadFormValues, value: string) => {
    const fieldRules = SHEET_FORM_VALIDATION_RULES[field];

    for (const [_, rule] of Object.entries(fieldRules)) {
      if (!rule.validate(value)) {
        return rule.message();
      }
    }

    return '';
  };

  const validateAllFields = () => {
    const newErrors: Partial<Record<keyof SheetUploadFormValues, string>> = {};

    Object.keys(SHEET_FORM_VALIDATION_RULES).forEach((field) => {
      const error = validateField(
        field as keyof SheetUploadFormValues,
        values[field as keyof SheetUploadFormValues]
      );
      if (error) {
        newErrors[field as keyof SheetUploadFormValues] = error;
      }
    });

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    if (validateAllFields()) {
      onSheetUpload(values);
    }
  };

  const handleOnFieldChange =
    (field: keyof SheetUploadFormValues) =>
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

  const isValid =
    Object.values(errors).every((error) => !error) &&
    Object.values(values).every((value) => value);

  return {
    values,
    errors,
    handleOnFieldChange,
    handleSubmit,
    isValid,
  };
};
