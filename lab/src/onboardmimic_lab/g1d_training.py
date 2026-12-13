"""Run in the external training environment, with no Lab imports."""
import json
from pathlib import Path
import sys


def check(dataset, template, counts, destination):
    import pyarrow.parquet as pq
    import yaml
    import torch
    from unifolm_wla.dataloader.multi_source_dataset.config import load_config
    from unifolm_wla.dataloader.multi_source_dataset.single_source_dataset import create_single_source_dataset
    lengths = {}
    for path in (dataset/'meta/episodes').rglob('*.parquet'):
        for row in pq.read_table(path, columns=['episode_index','length']).to_pylist():
            lengths[row['episode_index']] = row['length']
    if lengths != dict(enumerate(counts)):
        raise ValueError('episode count or frame count changed during export')
    config = yaml.safe_load(template.read_text())
    config['datasets'] = [d for d in config['datasets'] if d['name']=='G1D_Tabletop_Brainco']
    source, = config['datasets']
    path = dataset/'tabletop.yaml'
    def configure(root):
        config.update(data_base=str(root.parent), cache_dir=str(root.parent.parent/'cache'))
        source.update(enabled=True, data_path=root.name, precollected_stats_path=str(root))
        path.write_text(yaml.safe_dump(config, sort_keys=False))
    configure(dataset)
    cfg = load_config(path)
    loaded = create_single_source_dataset(cfg.datasets[0], cfg)
    sample = loaded[0]
    expected = set(range(26)) - {6, 19}
    if (tuple(sample['action'].shape) != (30,54) or tuple(sample['state'].shape) != (60,)
            or not torch.isfinite(sample['action']).all() or not torch.isfinite(sample['state']).all()
            or set(sample['action_mask'].nonzero().flatten().tolist()) != expected
            or set(sample['image_mask']) != {'head_left','cam_wrist_left','cam_wrist_right'}
            or not all(sample['image_mask'].values())):
        raise ValueError('invalid tabletop training sample or mask')
    configure(destination)
    print('Validated training window, action mask and images:', counts)


if __name__ == '__main__':
    check(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3]), Path(sys.argv[4]))
