import os,collections,sys,itertools,pathlib,hashlib,csv
import numpy as np
import schema
import geopandas
import shapely
import shapely.ops
from uafgi.util import schemautil,shputil,gisutil,ulam,gicollections,ogrutil
from akramms import downscale_snow
from akramms import config, r_experiment
from akramms import r_prepare,r_domain_builder,file_info
from akramms import d_ifsar, d_usgs_landcover

# Top-level experimental design for Alaska

# Root directory of studies in this experiment
name = __name__.rsplit('.', 1)[-1]    # e_alaska
root_dir = config.roots['PRJ'] / name
root_xdir = config.roots_lx['PRJ'] / name

dir = root_dir / 'db'
publish_dir = root_dir / 'publish'

# Map coordinate system we use
epsg = 3338    # Same as WKT; see https://espg.io
wkt = 'PROJCS["NAD83 / Alaska Albers",GEOGCS["GCS_North_American_1983",DATUM["D_North_American_1983",SPHEROID["GRS_1980",6378137,298.257222101]],PRIMEM["Greenwich",0],UNIT["Degree",0.017453292519943295]],PROJECTION["Albers"],PARAMETER["standard_parallel_1",55],PARAMETER["standard_parallel_2",65],PARAMETER["latitude_of_origin",50],PARAMETER["central_meridian",-154],PARAMETER["false_easting",0],PARAMETER["false_northing",0],UNIT["Meter",1]]'
resolution = 10    # 10m resolution for our DEM
pra_resolution = 5    # Use 5m DEM when computing PRAs
snow_density = 300    # [kg m-3], used for mosaic

# File describing WRF geometry, grid, etc.
wrf_geo_nc = config.HARNESS / 'data' / 'waigl' / 'wrf_era5' / '04km' / 'invar' / 'geo_em.d02.nc'

#forest_landcover_types = [42,43]    # NCLD Land Cover Classifications *Evergreen* and *Mixed Deciduous*
forest_landcover_types = [42]    # NCLD Land Cover Classifications *Evergreen* only


# ----------------------------------------------
# Named regions we typically query: (x0, y0, x1, y1)
extents = {
    'southcentral': [0,0,1,1],    # Dummy for now
}
# ----------------------------------------------
# Function extracts a DEM and writes it to a file
dem_img = d_ifsar.r_vrt('DTM').outputs[0]    # Master DEM image file
def extract_dem(poly, ofname, **kwargs):
    return d_ifsar.extract('DTM', poly, ofname, resample_algo='cubic', **kwargs) #resolution=resolution, **kwargs)

landcover_img = d_usgs_landcover.landcover_img # Master landcover image file
extract_landcover = d_usgs_landcover.extract    # Function to extract from master landcover
# ----------------------------------------------

# Define the domains within all of Alaska, each with an (idom, jdom) coordinate.
# NOTE: Domain size and margin MUST be an even multiple of the
#       gridcell spacing of the DEM (10m) and Forest (30m) files.
domain_size = (30000., 30000.)   # 30km^2
domain_margin = (7980,7980)    # 7980m margin
gridD = gisutil.DomainGrid(
    wkt,
    config.roots.syspath('{DATA}/fischer/AlaskaBounds.shp'),
    domain_size, domain_margin)

# One of the "Juneau" domains has coordinates (ix,iy) = (113,45)

# /vzip/ is a GDAL thing for shapefiles contained in .zip

experiment_region_zip = config.roots.syspath('{DATA}/dggs/Alaska_1%3A250%2C000.zip')
experiment_region_shp = f'/vsizip/{experiment_region_zip}/Alaska_1%3A250%2C000.shp'

# Schema of top-level tuple describing a single trial.
combo_schema = schema.Schema({
    'snow_dataset': schemautil.EnumField(
        {'ccsm', 'cfsr', 'gfdl'},
        "Available WRF Dataset to use in obtaining snow data"),
    'era': schemautil.EnumField({'past','future'},
        "First year of snow dataset to accumulate over"),
    'downscale_algo': schemautil.EnumField(
        {'select', 'lapse', 'curvelapse'},    # lapse=SE Alaska; curvelapse=SC Alaska.  Input & procedures are different.
        "Algorithm to use downscaling snow from WRF to RAMMS grid"),
    'forest': schemautil.EnumField(    # REQUIRED key for stdmosaic; see mosaic.py
        {'', 'For', 'NoFor'},    # Blank string in EnumField allows for wildcard forest in mosaic plotting
        "Use the forest file or not"),
    'return_period': schemautil.ParsedEnumField(
        int, repr,
        {10, 30, 100, 300},
        "Return period of avalanche hazard to consider."),
    'idom': schemautil.NullableInt(
        "x index of the Alaska sub-domain to run"),
    'jdom': schemautil.NullableInt(
        "y index of the Alaska sub-domain to run"),
})


combo_keys = list(combo_schema.schema.keys())
_Combo = collections.namedtuple('Combo', combo_keys)
class Combo(_Combo):
    def base_str(self):
        return f'{self.snow_dataset}-{self.era}-{self.downscale_algo}-{self.forest}-{self.return_period}'
    def __repr__(self):
        return f'{self.base_str()}-{self.idom:03d}-{self.jdom:03d}'

def snowfile(return_period, idom, jdom):
    """Creates the name of a snow file.
    idom,jdom:
        may be '*' to allow for wildcards and globbing."""

    sidom = idom if isinstance(idom,str) else f'{idom:03d}'
    sjdom = jdom if isinstance(jdom,str) else f'{jdom:03d}'

    ofname = dir / 'snow' / f'aksc5_ccsm_past_curvelapse_{return_period:03d}_{sidom}_{sjdom}.tif'

    return pathlib.Path(ofname)

def combo_to_snowfile_args(combo):
    return (
        combo.snow_dataset,
        combo.era, combo.downscale_algo,
        combo.return_period, combo.idom, combo.jdom)



# -------------------------------------------------------------
_root_dir = {
    'x': (root_xdir, 'x'),
    'arc': (root_dir, 'arc'),
    'xs': (root_dir, 'x')}

def combo_to_scenedir(combo, scenetype='x'):
    root_dir, stype = _root_dir[scenetype]

    trial_name = f'{name}-{combo.snow_dataset}-{combo.era}-{combo.downscale_algo}-{combo.forest}-{combo.return_period}'
    scene_name = f'{stype}-{combo.idom:03d}-{combo.jdom:03d}'    # Underscores would confuse things

    ret = root_dir / 'db' / trial_name / scene_name
#    print(f'combo_to_scene_dir({scenetype}) = {ret}')
    return ret

_pra_sizes = {'NoFor': ['L','M'], 'For': ['S','T']}
def pra_sizes(combo):
    """Determimes the PRA sizes we will compute in this experiment, for a given Combo."""
    return _pra_sizes[combo.forest]

# Avalanches that just wouldn't compute; so we ignore them when looking at job status
def ignore_ids():
    return [
#        ( Combo('ccsm', 1981, 2010, 'lapse', 'NoFor', 300, 123, 50), 203 ),
    ]


# -------------------------------------------------------------
def add_dem(makefile, idom, jdom, sanity_check=True, folder='dem', resolution=resolution):
    exp_mod = sys.modules[__name__]    # This module
    return makefile.add(r_experiment.r_ifsar(exp_mod, idom, jdom, sanity_check=sanity_check, folder=folder, resolution=resolution)).outputs[0]

def add_combo(makefile, combo, max_step=999):
    """Adds rules needed to set up (and also run) a trial. (step1)"""

    exp_mod = sys.modules[__name__]    # This module

    # Set of domains that cover our experiment region
    # (This file is the same for ALL trials)
# This is done in `akramms step1` so no need to do it here again.
#    makefile.add(r_experiment.r_active_domains(exp_mod))

    # DTM and Forest (landcover==42)
    pra_dem_tif = add_dem(makefile, combo.idom, combo.jdom, folder='pra_dem', resolution=pra_resolution)
    dem_tif = add_dem(makefile, combo.idom, combo.jdom, folder='dem', resolution=resolution)

    # Forest File
    landcover_tif = makefile.add(r_experiment.r_landcover(
        exp_mod, combo.idom, combo.jdom)).outputs[0]
    forest_tif = makefile.add(r_experiment.r_forest(
        exp_mod, combo.idom, combo.jdom)).outputs[0]

    # Snow downscaling
    if combo.downscale_algo == 'curvelapse':
#        snow_fname = config.HARNESS / 'outputs/wrf_era5_agg3' / f'acsnow_agg3_4km_1940_2023_{combo.return_period:03d}.tif'
#        sx3I_tif = makefile.add(r_experiment.r_curvesnow(
#            exp_mod, snow_fname, combo.idom, combo.jdom, combo.return_period)).outputs[0]
        sx3I_tif = r_experiment.add_curvesnow_rules(makefile, exp_mod, combo, wrf_geo_nc, resolution)

#    elif combo.downscale_algo == 'sclapse':
#        snow_fname = config.HARNESS / 'outputs/wrf_era5_agg3' / f'acsnow_agg3_4km_1940_2023_{combo.return_period:03d}.tif'
#        sx3I_tif = makefile.add(r_experiment.r_scsnow(
#            exp_mod, snow_fname, combo.idom, combo.jdom, combo.return_period)).outputs[0]
    elif combo.downscale_algo == 'lapse':
        makefile.add(r_experiment.r_dfcA(exp_mod))
        snow_fname = config.HARNESS / 'outputs/wrf_fut_agg3' / f'acsnow_agg3_4km_2070_2099_{combo.return_period:03d}.tif'
        sx3I_tif = makefile.add(r_experiment.r_snow(
            exp_mod, combo.snow_dataset, combo.downscale_algo,
            combo.era, combo.idom, combo.jdom)).outputs[0]
    else:
        raise ValueError(f'Illegal downscale_algo: {combo.downscale_algo}')

    if max_step <= 2:
        return


    # Convert Combo to a scene_dir / scen_args
    scene_dir = os.path.join(exp_mod.dir, combo_to_scenedir(combo))

    # Determine which parts of the domain are interior (vs margin)
    # Coordinates are in (i,j) space relative to full-margin domain's origin
    domain_margin = gridD.poly(combo.idom, combo.jdom, margin=True)
    domain = gridD.poly(combo.idom, combo.jdom, margin=False)

    kwargs = dict(
        resolution=resolution,
        pra_resolution=pra_resolution,
        # Bounds of interior, in the (i,j) space of the full-with-margin domain
        # https://stackoverflow.com/questions/20474549/extract-points-coordinates-from-a-polygon-in-shapely
        domain = list(np.asarray(domain.exterior.coords).reshape(-1)),
        domain_margin = list(np.asarray(domain_margin.exterior.coords).reshape(-1)),

        return_periods=(combo.return_period,),
        forests=((1 if combo.forest=='For' else 0),),
        pra_dem_file=pra_dem_tif,
        dem_file=dem_tif,
        snow_file=sx3I_tif)
    kwargs['forest_file'] = forest_tif

    # Print out what we've got!
    print('------ Rules to Prepare Scene:')
    print(f'   scene_dir: {scene_dir}')
    for k,v in kwargs.items():
        print(f'   {k}: {v}')
    rule,scene_args = r_prepare.prepare_scene_rule(
        scene_dir, defaults='alaska', **kwargs)
    makefile.add(rule)
    print('   --- prepare inputs')
    for inp in rule.inputs:
        print(f'   {inp}')
    print('   --- prepare outputs')
    for out in rule.outputs:
        print(f'   {out}')

    # Return files produced by this experiment
    return file_info.ComboInfo(scene_dir, dem_tif, landcover_tif, forest_tif, sx3I_tif), scene_args

##    stages.add_stage0_rules(makefile, scene_dir)
#def add_experiment(makefile, combos):
##    add_dem(makefile, 0, 0, sanity_check=False)    # Get the origin scene
##    add_dem(makefile, 1, 0, sanity_check=False)    # Get the origin scene
##    add_dem(makefile, 55, 0, sanity_check=False)    # Get the origin scene
##    add_dem(makefile, 113, 0, sanity_check=False)    # Get the origin scene
#    for combo in combos:
#        print(f'----- Adding Combo: {combo}')
#        add_combo(makefile, combo)


def mosaic_filter(df):
    """Filters low-elevation avalanches based on advanced criteria.
    df:
        Result of extent.read_annotated_extent()
    Returs: df_include, df_exclude
        Splits df into avalanches to include, and avalanches to exclude.
    """
    # Separate
#    df = df[df['Mean_DEM'] < 300]
    keep = np.logical_or(
        df['Mean_DEM'] >= 300,
        np.logical_and(
            (((df.rel_n41 + df.rel_n43) / df.rel_n) < 0.3),
            (((df.ext_n42 + df.ext_n43) / df.ext_n) < 0.3)))
    df_include = df[keep]
    df_exclude = df[~keep]

    return df_include, df_exclude
# -------------------------------------------------------------
# Degenerate tiles we do NOT want to run (blacklist)
exclude_tiles = {}

def all_domains():
    domains_margin_shp = os.path.join(dir, f'{name}_domains_margin.shp')
    domains_df = shputil.read_df_noshapes(domains_margin_shp)
    domains_df = domains_df.set_index(['idom', 'jdom'])
    domains_ij = domains_df.index.tolist()
    domains_ij = [ij for ij in domains_ij if ij not in exclude_tiles]
#    domains_ij = [(row.idom, row.jdom) for row in domains_df.itertuples(index=False)]
    return domains_ij


exclude = {
    (99,43),    # eCognition hung on this coastal tile
}
def sort_spiral(tiles, x0, y0):
    """Use Ulam Spiral out from a central domain tile"""

    tiles = set(tiles)

    # High prioirty domains
    # (Code usese x/y and i/j interchangibly here)
    for n in itertools.count(start=0, step=1):
        dxy = ulam.n_to_xy(n)
        ij = (x0 + dxy[0], y0 + dxy[1])
        if ij in tiles:
            yield ij
            tiles.remove(ij)
            if len(tiles) == 0:
                return


def split_domains2(domains, ix):
    """Splits the domains in 2 parts"""
    for ij in domains:
        m = hashlib.sha256()
        m.update(ij[0].to_bytes(2, 'big'))
        m.update(ij[1].to_bytes(2, 'big'))
        x = m.digest()[0]
        if x%2 == ix:
            yield ij


def myfn():
    print('mmmmyfn')
    return


def road_outlines():
    roads_zip = config.HARNESS / 'data' / 'fischer' / 'AKDOTRoads_Albers_Clipped.zip'
    df = geopandas.read_file(f'zip://{roads_zip}')
    cutout_fn = lambda road_tiles: list((idom,jdom) for idom,jdom in road_tiles if idom >= 74 and idom <= 100) 
    yield df, cutout_fn
    # Cut out extra roads in Southeast and Aleutians


    roads_zip = config.HARNESS / 'data' / 'wolken' / 'AdditionalAvalancheRoads_Albers.zip'
    df = geopandas.read_file(f'zip://{roads_zip}')
    yield df, lambda x: x    # Cut out nothing

# Different subsets of combos to try when running the experiment
def _full(segments):
    """Yields the combos for the FULL experiment.
    REQUIRES: domains.shp and domains_margin.shp
    """

    # Limit to only certain tiles (high priority SC Alaska)
    limit_shp = config.HARNESS / 'data' / 'fischer' / 'SCAreaHigh.shp'
    limit_mpoly = ogrutil.read_multi_polygon(limit_shp)
    df = gridD.intersecting_tiles(limit_mpoly)#.sort_values(['jdom','idom'])
    limit_set = set(zip(df.idom, df.jdom))

    tiles = dict()

    # Add super high priority tiles, roads we want done now.
    tiles.update((ijdom,None) for ijdom in 
        ((94,33), (94,34), (95,37), (81,35), (81,36), (81,37), (80,35), (82,39), (81,39), (80,40)))

    # Add the road / rail belt
    if 'roads' in segments:

        for df,cutout_fn in road_outlines():
            df['geometry'] = df.geometry.map(lambda shp: shp.buffer(7000))    # Add 7km margin around road
            roads_mlines = shapely.ops.unary_union(list(df.geometry))
            df = gridD.intersecting_tiles(roads_mlines)
            road_tiles = list(zip(df.idom, df.jdom))
            road_tiles = cutout_fn(road_tiles)
        #    road_tiles = list((idom,jdom) for idom,jdom in road_tiles if jdom >= 26)    # Cut out everything north of Fairbanks    
            tiles.update((ijdom,None) for ijdom in road_tiles if ijdom not in tiles)


    if 'central' in segments:
        # Add the Talkeeta Mountains
        limit_set.update((
            (83,38), (83,37), (83,36), (83,35),
            (84,37), (84,36), (84,35),
            (85,36), (85,35),
            (86,36), (86,35),
            (87,36), (87,35),
            (82,35), (82,36), (82,37), (82, 38),     # Parks Highway west of SC
    #        (82,34), (83,34), (83,33), (83,32), (84,32), (84,31),    # Parks Highway north through Denali
            ))
        avoid = {(75,52), (75,51), (76,50), (77,49), (90,45)}
        tiles.update((ijdom,None) for ijdom in sort_spiral(limit_set, 83, 40) if ijdom not in avoid)


    # Add Kodiak Island
    if 'kodiak' in segments:
        limit_zip = str(config.HARNESS / 'data' / 'fischer' / 'KodiakOutline.zip')
        limit_shp = f'/vsizip/{limit_zip}/KodiakOutline.shp'
        limit_mpoly = ogrutil.read_multi_polygon(limit_shp)
        df = gridD.intersecting_tiles(limit_mpoly)
        new_tiles = list(zip(df.idom, df.jdom))
        avoid = {(74,53), (75,52), (75,51), (76,50), (77,49),}    # Extraneous tiles to remove
        tiles.update((ijdom,None) for ijdom in new_tiles if (ijdom not in avoid) and (ijdom not in tiles))

    # Add Alsaka and St. Elias ranges by hand
    if 'mountains' in segments:
        new_tiles = [
            # West of Parks Highway
            (81,33), (80,33), (79,33),
            (81,34), (80,34), (79,34), (78,34),
            (79,35), (78,35),

            # East of Parks Highway
#            (85,28), (86,28),
#            (86,29), (87,29), 
            (85,30), (86,30), (87,30),
            (86,31), (87,31), (88,31),

            # East of Richardson Highway
            (91,31), (91,32),

            # St. Elias Mountains
            (92,35), (93,35), (94,35), (95,35), (96,35),
            (92,36), (93,36), (94,36), (95,36), (96,36), (97,36), (98,36),

            # East of St. Elias Mountains to Canadian Borer
            (97,37), (98,37),
            (97,38), (98,38), (99,38),

            # Carl Glacier
            (97,35), (97,34),

            # Mount Hayes
            (78,38), (79,38),
            (78,39), (79,39),
            (77,40), (78,40), (79,40),
            (77,41), (78,41), (79,41),
            (77,42), (78,42), (79,42),
            (76,43), (77,43), (78,43),
            (76,44), (77,44), (78,44),

            # Katmai Wilderness
            (75,50), (74,50),
            (75,51), (74,51), (73,51),

        ]
        tiles.update((ijdom,None) for ijdom in new_tiles if ijdom not in tiles)


    # Remove tiles that do not intersect with land!
    # (And covert to a list)
    df = geopandas.read_file(dir / f'{name}_domains.shp')    # All Alaska tiles, no ocean tiles
    land_tiles = set(zip(df.idom, df.jdom))
    tiles = [ijdom for ijdom in tiles.keys() if ijdom in land_tiles]

    # Remove dynamically excluded tiles
    exclude_tiles_csv = dir / 'exclude_tiles.csv'
    if os.path.isfile(exclude_tiles_csv):
        excludes = set()
        with open(exclude_tiles_csv) as fin:
            reader = csv.reader(fin)
            for row in reader:
                excludes.add(tuple(int(x) for x in row))
        tiles = [ijdom for ijdom in tiles if ijdom not in excludes]


    # Generate set of trials
    snow = 'ccsm'
    downscale_algo = 'curvelapse'
#    for return_periods in [[30,300], [10,100]]:
    for return_periods in [[30,300, 10,100]]:
        for idom,jdom in tiles:    # Spiral around Anchorage
            for era in ['past']:    # also 'future'
                for return_period in return_periods:
                    for forest in ('NoFor','For'):
                        yield Combo(snow, era, downscale_algo, forest, return_period, idom, jdom)


def full():
    for combo in _full({'central', 'kodiak', 'roads', 'mountains'}):
        yield combo

def central():
    for combo in _full({'central'}):
        yield combo

def kodiak():
    for combo in _full({'kodiak'}):
        yield combo

def roads():
    for combo in _full({'roads'}):
        yield combo



# Two independent runs that can go in parallel
def full0():
    return full(0)
def full1():
    return full(1)


def one():
    # Generate set of trials
    snow = 'ccsm'
    downscale_algo = 'curvelapse'
    idom,jdom = (83,40)
    era = 'past'
    return_period = 30
#    forest = 'NoFor'
    for forest in ('NoFor','For'):
        yield Combo(snow, era, downscale_algo, forest, return_period, idom, jdom)

def anchorage_tiles():
    tiles = [(84,41), (85,41)]    #Priority tiles where we have info
    for idom in (83,84,85):
        for jdom in (38,39,40,41):
            tiles.append((idom,jdom))
    return gicollections.eliminate_duplicates_inplace(tiles)




def anchorage():
    """Municipality of Anchorage"""
    snow = 'ccsm'
    downscale_algo = 'curvelapse'
    era = 'past'

    for idom,jdom in anchorage_tiles():
#        for return_period in (30,):    # DEBUG
        for return_period in (10,30,100,300):
            for forest in ('NoFor','For'):
                yield Combo(snow, era, downscale_algo, forest, return_period, idom, jdom)





def talkeena():
    snow = 'ccsm'
    downscale_algo = 'curvelapse'
    era = 'past'

    for idom,jdom in [(84,36)]:
        for return_period in (30,):    # DEBUG
#        for return_period in (10,30,100,300):
            for forest in ('NoFor','For'):
                yield Combo(snow, era, downscale_algo, forest, return_period, idom, jdom)





