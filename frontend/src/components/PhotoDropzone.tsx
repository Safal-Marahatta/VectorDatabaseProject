import { useState } from 'react';
import { type FileRejection, useDropzone } from 'react-dropzone';

const MAX_PHOTOS = 5;
const MAX_BYTES = 10 * 1024 * 1024;

export interface SelectedPhoto {
  file: File;
  url: string;
}

interface PhotoDropzoneProps {
  photos: SelectedPhoto[];
  onChange: (photos: SelectedPhoto[]) => void;
}

function rejectionMessage(rejections: FileRejection[]): string {
  const codes = rejections.flatMap((rejection) => rejection.errors.map((error) => error.code));
  if (codes.includes('file-too-large')) {
    return 'Each photo must be 10 MB or smaller.';
  }
  if (codes.includes('file-invalid-type')) {
    return 'Please choose JPEG, PNG or WebP images.';
  }
  return `You can add up to ${MAX_PHOTOS} photos.`;
}

export function PhotoDropzone({ photos, onChange }: PhotoDropzoneProps) {
  const [error, setError] = useState<string | null>(null);

  const onDrop = (accepted: File[], rejected: FileRejection[]) => {
    const room = MAX_PHOTOS - photos.length;
    const tooMany = accepted.length > room;
    setError(rejected.length > 0 ? rejectionMessage(rejected) : null);
    if (tooMany) {
      setError(`You can add up to ${MAX_PHOTOS} photos.`);
    }
    const added = accepted.slice(0, room).map((file) => ({ file, url: URL.createObjectURL(file) }));
    onChange([...photos, ...added]);
  };

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: { 'image/jpeg': [], 'image/png': [], 'image/webp': [] },
    maxSize: MAX_BYTES,
  });

  const remove = (photo: SelectedPhoto) => {
    URL.revokeObjectURL(photo.url);
    onChange(photos.filter((other) => other !== photo));
  };

  return (
    <div>
      <div
        {...getRootProps()}
        className={`cursor-pointer rounded-xl border-2 border-dashed p-10 text-center transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#222] ${
          isDragActive ? 'border-[#222] bg-gray-100' : 'border-gray-300 bg-white hover:bg-gray-50'
        }`}
      >
        <input {...getInputProps()} aria-label="Choose cat photos" />
        <p className="font-semibold text-[#222]">Drop cat photos here, or click to choose</p>
        <p className="mt-1 text-sm text-gray-500">
          1 to {MAX_PHOTOS} photos. JPEG, PNG or WebP, up to 10 MB each.
        </p>
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm font-medium text-red-700">
          {error}
        </p>
      )}

      {photos.length > 0 && (
        <ul className="mt-4 flex flex-wrap gap-3">
          {photos.map((photo, index) => (
            <li key={photo.url} className="relative">
              <img
                src={photo.url}
                alt={`Your upload ${index + 1}`}
                className="h-24 w-24 rounded-xl border border-gray-200 object-cover"
              />
              <button
                type="button"
                onClick={() => remove(photo)}
                aria-label={`Remove photo ${index + 1}`}
                className="absolute -right-2 -top-2 h-7 w-7 rounded-full bg-[#222] text-sm font-bold text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-[#222]"
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
