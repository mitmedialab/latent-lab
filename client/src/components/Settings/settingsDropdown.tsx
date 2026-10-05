import { useState } from 'react';
import { Tooltip } from '@mui/material';
import styles from './settingsDropdown.module.css';
import { IoMdInformationCircleOutline } from 'react-icons/io';

interface SettingsDropdownProps<T extends string | number | readonly string[]> {
    title: string;
    updateSettingsRef: (newValue: T) => void;
    initialSelected: T;
    options: Record<string, T>;
    tooltipContent?: React.ReactNode;
}

const SettingsDropdown = <T extends string | number | readonly string[]>({
    title,
    updateSettingsRef,
    initialSelected,
    options,
    tooltipContent,
}: SettingsDropdownProps<T>) => {
    const [selected, setSelected] = useState<T>(initialSelected);

    return (
        <div className={`${styles.dropdownContainer}`}>
            <div className={`${styles.dropdownTitleContainer}`}>
                <div className={`${styles.dropdownTitle}`}>{title}</div>
                <Tooltip
                    title={tooltipContent || ''}
                    placement="bottom"
                    arrow
                >
                    <span style={{ cursor: 'help', display: 'flex', alignItems: 'center' }}>
                        <IoMdInformationCircleOutline
                            className={`${styles.infoIcon}`}
                        />
                    </span>
                </Tooltip>
            </div>
            <select
                className={`${styles.dropdownSelector}`}
                value={selected}
                onChange={(event) => {
                    const newSelected = event.target.value as T;
                    updateSettingsRef(newSelected);
                    setSelected(newSelected);
                }}
            >
                {Object.entries(options)
                    .filter(([key, value]) => isNaN(Number(value)))
                    .map(([key, value]) => (
                        <option
                            key={key}
                            className={`${styles.dropdownOption}`}
                            value={value}
                        >
                            {value}
                        </option>
                    ))}
            </select>
        </div>
    );
};

export default SettingsDropdown;
