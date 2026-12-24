# Fundamental stuff needed to run an experiment.

import functools,pathlib
import math,os,subprocess
import numpy as np
from osgeo import ogr,gdal
import shapely,geopandas,pyproj
import pandas as pd
from uafgi.util import make,gisutil,gdalutil,shputil
from akramms import config
from akramms import downscale_snow, plot_downscale
#from akramms import d_ifsar, d_usgs_landcover

 # -----------------------------------------------------
def _ring_to_poly(ring):
#    print('ring ', ring)
    npoints = ring.GetPointCount()
    points = list()
    for p in range(0,npoints):
        x,y,z = ring.GetPoint(p)
        points.append(shapely.geometry.Point(x,y))
#    print('len points ', len(points))
    return shapely.geometry.Polygon(points)

def load_experiment_region(experiment_region_shp):
    """Loads expmod.experiment_region (coastal outlines) as a Shapely Multi-Polygon"""
    # Load the experiment region and convert to Shapely Polygon
    driver = ogr.GetDriverByName('ESRI Shapefile')
    print('Opening shapefile ', experiment_region_shp)
    src_ds = driver.Open(experiment_region_shp)
    src_lyr = src_ds.GetLayer()   # Put layer number or name in her
    polygons = list()
    while True:
        feature = src_lyr.GetNextFeature()
        # If this is one big MultiPolygon there will be only ONLY feature
        # If it is many Polygons, there will be MANY features.
        if feature is None:
            break

        geom = feature.GetGeometryRef()
        geom_name = geom.GetGeometryName()  # POLYGON OR MULTIPOLYGON
        if geom_name == 'POLYGON':
#                print('geocount ', geom.GetGeometryCount())
            ring = geom.GetGeometryRef(0)
            polygons.append(_ring_to_poly(ring))
        else:    # Multi Polygon
            npoly = geom.GetGeometryCount()
            for ix in range(npoly):
                ring = geom.GetGeometryRef(ix).GetGeometryRef(0)
                polygons.append(_ring_to_poly(ring))

    print('len polygons ', len(polygons))
    experiment_region = shapely.geometry.MultiPolygon(polygons)
#        print(experiment_region)
    return experiment_region

@functools.lru_cache()
def r_active_domains(exp_mod):
    """Writes a shapefile defining the domains for THIS experiment that will be used...

    exp_mod:
        Root directory for the overall experiment (includes individual trials inside).
    gridD: DomainGrid
        The set of domains
    experiment_region_shp:
        A shapefile covering *just* the region that needs to be covered
    Output:
        {exp_name}_domains.shp:
            The domains from griD that touch the experiment_region_shp
            Includes columns ix,iy giving indices of each domain.
        {exp_name}_domains.zip:
            Zipped shapefile
        {exp_name}_domains_margin.shp:
            Same as {exp_name}_domains.shp, but includes margin.
            This is the domain that will be used for eCognition (and subsetted for RAMMS).
        {exp_name}_domains_margin.zip:
            Zipped shapefile
    """

    gridD = exp_mod.gridD


    # Load the experiment_region as a Shapely Multipolygon
    domains_shp = exp_mod.dir / f'{exp_mod.name}_domains.shp'
    domains_margin_shp = exp_mod.dir / f'{exp_mod.name}_domains_margin.shp'

    domains_zip = exp_mod.dir / f'{exp_mod.name}_domains.zip'
    domains_margin_zip = exp_mod.dir / f'{exp_mod.name}_domains_margin.zip'

    def action(tdir):
        experiment_region = load_experiment_region(exp_mod.experiment_region_shp)

        # Compute the gridcells
        rows = list()
        for iy in range(0, gridD.ny):
            print(f'Computing domains iy={iy}')
            for ix in range(0, gridD.nx):
                domain = gridD.poly(ix, iy)
                if domain.intersects(experiment_region):
                    domain_margin = gridD.poly(ix, iy, margin=True)
                    rows.append((ix,iy,domain,domain_margin))

        df = pd.DataFrame(rows, columns=('idom', 'jdom', 'domain', 'domain_margin'))
        df.idom = df.idom.astype('int32')
        df.jdom = df.jdom.astype('int32')
#        df = df.astype({'idom':'int', 'jdom':'int'})
        df = geopandas.GeoDataFrame(df, geometry='domain')

        os.makedirs(exp_mod.dir, exist_ok=True)

        # https://stackoverflow.com/questions/67088140/exporting-a-geopandas-dataframe-to-a-zipped-shapefile-directly
        # shputil.write_df(df[['idom', 'jdom', 'domain']], 'domain', 'MultiPolygon', domains_shp, wkt=exp_mod.wkt, zip_format=True)
        geopandas.GeoDataFrame(df[['idom', 'jdom', 'domain']], geometry='domain').to_file(
            str(domains_shp), driver='ESRI Shapefile', crs=pyproj.CRS.from_user_input(exp_mod.wkt), engine="fiona")
        shputil.shp_to_zip(domains_shp, domains_zip)


        # shputil.write_df(df[['idom', 'jdom', 'domain_margin']], 'domain_margin', 'MultiPolygon', domains_margin_shp, wkt=exp_mod.wkt, zip_format=True)
        geopandas.GeoDataFrame(df[['idom', 'jdom', 'domain_margin']], geometry='domain_margin').to_file(str(domains_margin_shp), driver='ESRI Shapefile', crs=pyproj.CRS.from_user_input(exp_mod.wkt), engine="fiona")
        shputil.shp_to_zip(domains_margin_shp, domains_margin_zip)

    return make.Rule(action, [exp_mod.experiment_region_zip],
        [domains_shp, domains_margin_shp, domains_zip, domains_margin_zip])

# -----------------------------------------------------------------------
@functools.lru_cache()
def r_ifsar(exp_mod, idom, jdom, sanity_check=True, folder='dem', resolution=None):
    """Select out a portion of the overall IFSAR digital terrain model dataset, for one domain.

    exp_mod:
        Python module defining the experiment (eg: akramms.e_alaska)
    type:
        DTM / DSM / etc.
        (Actually we just use the DTM)
    idom, jdom:
        Index of the domain to select out.
    folder:
        Name of folder to put output file in ('dem' or 'pra_dem')
    Output:
        {type}/{exp_mod.name}_{type}_{idom:03d}_{jdom:03d}
    """
    if resolution is None:
        resolution = exp_mod.resolution

    #ifsar_vrt = d_ifsar.r_vrt(type).outputs[0]
    ofname = exp_mod.dir / folder / f'{exp_mod.name}_{folder}_{idom:03d}_{jdom:03d}.tif'

    def action(tdir):
        poly = exp_mod.gridD.poly(idom, jdom, margin=True)
        return exp_mod.extract_dem(poly, ofname, sanity_check=True, resolution=resolution)
    return make.Rule(action, [exp_mod.dem_img], [ofname])
# -----------------------------------------------------------------------
@functools.lru_cache()
def r_landcover(exp_mod, idom, jdom):
    """Select out a portion of the overall USGS landcover map.
    exp_mod:
        Python module defining the experiment (eg: akramms.e_alaska)
    idom, jdom:
        Index of the domain to select out.
    Output: {exp_mod.name}_landcover_{idom:03d}_{jdom:03d}.tif
        Landcover selected for the given region.
    """

    ofname = os.path.join(exp_mod.dir, 'landcover', f'{exp_mod.name}_landcover_{idom:03d}_{jdom:03d}.tif')

    def action(tdir):
        poly = exp_mod.gridD.poly(idom, jdom, margin=True)
#        return d_usgs_landcover.extract(poly, ofname)
        return exp_mod.extract_landcover(poly, ofname)
    return make.Rule(action, [exp_mod.landcover_img], [ofname])
# -----------------------------------------------------------------------
@functools.lru_cache()
def r_forest(exp_mod, idom, jdom):
    """Convert a landcover file to a forest file."""

    landcover_tif = r_landcover(exp_mod, idom, jdom).outputs[0]
    ofname = os.path.join(exp_mod.dir, 'forest', f'{exp_mod.name}_forest_{idom:03d}_{jdom:03d}.tif')
    def action(tdir):
        grid_info, landcover, landcover_nd = gdalutil.read_raster(landcover_tif)

        # Convert to forest
#        forest = (landcover == 42)
        # Evergreen & Mixed Forests count as "forest" for us.
        # 41=Deciduous Forest does NOT count beause much of it is smaller Alder that bends down in the face of an avalanche.
#        forest = np.isin(landcover, [42,43])    # NCLD Land Cover Classifications
        forest = np.isin(landcover, exp_mod.forest_landcover_types)    # NCLD Land Cover Classifications

        # Write it out!
        os.makedirs(os.path.split(ofname)[0], exist_ok=True)
        gdalutil.write_raster(ofname, grid_info, forest, 255, type=gdal.GDT_Byte)

        # Add statistics in a .tif.aux.xml file
        # (Needed by the ArcGIS prep script)
        # https://gis.stackexchange.com/questions/208996/how-to-create-raster-statistics-with-gdal-externally
        cmd = ['gdalinfo', '-stats', '-hist', ofname]
        subprocess.run(cmd, check=True)


    return make.Rule(action, [landcover_tif], [ofname])

# -----------------------------------------------------------------------
@functools.lru_cache()
def r_dfcA(exp_mod):
    """dfc = distance from coast
    It is computed from the IFSAR DTM file."""

    distance_from_coastA_tif = os.path.join(
        exp_mod.dir, f'{exp_mod.name}_DFC.tif')
    geo_nc = config.roots.join('DATA', 'lader', 'sx3', 'geo_southeast.nc')

    return downscale_snow.r_distance_from_coast(geo_nc, distance_from_coastA_tif)
# -----------------------------------------------------------------------
@functools.lru_cache()
def r_snow(exp_mod, snow_dataset, downscale_algo, year0, year1, idom, jdom):
    """Downscales snow from WRF.
    rules: {Rule, ...}
        Add sub-rules here!
    snow_dataset:
        Which kind of model / reanlysis run to use.
        Eg: 'cfsr'
    downscale_algo: {select, lapse}
        Algorithm to use in downscaling WRF snow.
    exp_mod:
        Python module defining the experiment (eg: akramms.e_alaska)
    Output: {exp_mod.name}_{snow_dataset}_{idom}_{jdom}
        Snow downscaled and selected for a given region (with margins)
    """

    # Determine input filenames
    geo_nc = config.roots.join('DATA', 'lader', 'sx3', 'geo_southeast.nc')

    sx3_files = list()
    for year in range(year0,year1+1):
        sx3_files.append(config.roots.join('DATA', 'lader', 'sx3', f'{snow_dataset}_sx3_{year}.nc'))

    domains_margin_shp = os.path.join(exp_mod.dir, f'{exp_mod.name}_domains_margin.shp')
    dem_tif = r_ifsar(exp_mod, idom, jdom).outputs[0]
    inputs = [dem_tif, domains_margin_shp, geo_nc] + sx3_files

    if downscale_algo == 'lapse':
        dfcA_tif = r_dfcA(exp_mod).outputs[0]
        inputs.append(dfcA_tif)

    # Determine output filename
#    ofname = os.path.join(exp_mod.dir, 'snow',
#        f'{exp_mod.name}_{snow_dataset}_{year0}_{year1}_{downscale_algo}_{idom:03d}_{jdom:03d}.tif')
    ofname = exp_mod.snowfile(snow_dataset, year0, year1, downscale_algo, idom, jdom)

    def action(tdir):
        if downscale_algo == 'lapse':
            downscale_snow.downscale_sx3_with_lapse(
                sx3_files, geo_nc,
                dfcA_tif, dem_tif,
                ofname)
        else:
            raise ValueError(f'Unsupported downscale_algo: {downscale_algo}')

    return make.Rule(action, inputs, [ofname])
# -----------------------------------------------------------------------

# If snow_fname is missing from caller, here is what it needs:
#   if snow_dataset == 'ccsm':
#        ifname = config.roots.join('HARNESS', 'outputs', 'wrf_era5_agg3', f'acsnow_agg3_4km_1940_2023_{return_period:03d}.tif')
#    else:
#        ifname = config.roots.join('HARNESS', 'outputs', 'wrf_fut_agg3', f'acsnow_fut_4km_1979_2100_{return_period:03d}.tif')

  

@functools.lru_cache()
def r_scsnow(exp_mod, snow_fname, idom, jdom, return_period):
    """Downscales snow from WRF.
    rules: {Rule, ...}
        Add sub-rules here!
    snow_dataset:
        Which kind of model / reanlysis run to use.
        Eg: 'cfsr'
    downscale_algo: {select, lapse}
        Algorithm to use in downscaling WRF snow.
    exp_mod:
        Python module defining the experiment (eg: akramms.e_alaska)
    Output: {exp_mod.name}_{snow_dataset}_{idom}_{jdom}
        Snow downscaled and selected for a given region (with margins)
    """

    # Determine input filenames
#    geo_nc = config.roots.join('DATA', 'lader', 'sx3', 'geo_southeast.nc')

    domains_margin_shp = os.path.join(exp_mod.dir, f'{exp_mod.name}_domains_margin.shp')
    dem_tif = r_ifsar(exp_mod, idom, jdom).outputs[0]
    inputs = [dem_tif, domains_margin_shp, snow_fname]

    # Determine output filename
    ofname = exp_mod.snowfile(return_period, idom, jdom)

    def action(tdir):
        downscale_snow.downscale_acsnow_with_sclapse(
            snow_fname, exp_mod.wrf_geo_nc, dem_tif, ofname)

    return make.Rule(action, inputs, [ofname])

# -----------------------------------------------------------------------
@functools.lru_cache()
def r_curvesnow(exp_mod, snow_fname, idom, jdom, return_period):
    """Downscales snow from WRF.
    rules: {Rule, ...}
        Add sub-rules here!
    snow_dataset:
        Which kind of model / reanlysis run to use.
        Eg: 'cfsr'
    downscale_algo: {select, lapse}
        Algorithm to use in downscaling WRF snow.
    exp_mod:
        Python module defining the experiment (eg: akramms.e_alaska)
    Output: {exp_mod.name}_{snow_dataset}_{idom}_{jdom}
        Snow downscaled and selected for a given region (with margins)
    """

    snow_fname = pathlib.Path(snow_fname)

    # Determine input filenames
#    geo_nc = config.roots.join('DATA', 'lader', 'sx3', 'geo_southeast.nc')

#    domains_margin_shp = os.path.join(exp_mod.dir, f'{exp_mod.name}_domains_margin.shp')
    lapse_curve_ifname = downscale_snow.lapse_curve_fname(snow_fname)
    dem_tif = r_ifsar(exp_mod, idom, jdom).outputs[0]
    inputs = [dem_tif, snow_fname, lapse_curve_ifname]

    # Determine output filename
    ofname = exp_mod.snowfile(return_period, idom, jdom)

    def action(tdir):
        downscale_snow.downscale_acsnow_lapsecurve(
            snow_fname, lapse_curve_ifname, exp_mod.wrf_geo_nc, dem_tif, ofname)

    rule = make.Rule(action, inputs, [ofname])
    return rule
# -----------------------------------------------------------------------
def add_curvesnow_rules(makefile, exp_mod, combo, geo_nc, snow_fname, resI):
#    snow_fname = config.HARNESS / 'outputs/wrf_era5_agg3' / f'acsnow_agg3_4km_1940_2023_{combo.return_period:03d}.tif'
    agg3_fname = snow_fname    # Synonym

    # -------------- Rules to create the lapse curve. This is only run ONCE per WRF run.
    # Create the continuity objective function for downscaling... done by extracting
    # 10m gridcells near the boundaries of each 4km gridcell.  This is done
    # once per j row to aid in parallelization.
    downscale_snow.add_downscale_objective(makefile, agg3_fname, resI=resI)

    # Consolide all the individual j rows into one file
    rule = downscale_snow.r_consolidate_objective(agg3_fname, resI=resI)
    makefile.add(rule)

    # Determine the lapse curve by optimizing continuity
    rule = downscale_snow.r_lapse_curve(geo_nc, agg3_fname)
    makefile.add(rule)

    # For validation, spatially plot the places where there is
    # mismatch between WRF gridcells.
    rule = plot_downscale.r_plot_downerr(geo_nc, agg3_fname)
    makefile.add(rule)

    # ------------- Rule to downscale. This is run per combo
    # Do the actual downscaling
    sx3I_tif = makefile.add(r_curvesnow(
        exp_mod, snow_fname, combo.idom, combo.jdom, combo.return_period)).outputs[0]

    return sx3I_tif
