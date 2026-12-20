import os
import numpy as np
import pyproj
import pandas as pd
import geopandas
from akramms import config, downscale_snow, plot_downscale
import akramms.experiment.aksc5c as expmod
from uafgi.util import wrfutil,gisutil,gdalutil,gisutil
import flopy.discretization.structuredgrid
import flopy.utils.gridintersect
import shapely.ops
from osgeo import gdal
from akramms import d_ifsar
from uafgi.util import make
import scipy.optimize

from akramms import parse

akclimate_ifname = config.HARNESS / 'data/fischer/AKCLIMATE/AKCLIMATE_1940_2023_max3.pik.gz'


past_geo = config.HARNESS / 'data/waigl/wrf_era5/04km/invar/geo_em.d02.nc'
past_data = config.HARNESS / 'outputs/wrf_era5_agg3'

fut_geo = config.HARNESS / 'data/hutton/wrf_fut/geo_em_files/geo_em_4km.nc'
fut_data = config.HARNESS / 'outputs/wrf_fut_agg3'

geo_and_data = [
    (past_geo, past_data / 'acsnow_agg3_4km_1940_2023_010.tif'),
    (past_geo, past_data / 'acsnow_agg3_4km_1940_2023_030.tif'),
    (past_geo, past_data / 'acsnow_agg3_4km_1940_2023_100.tif'),
    (past_geo, past_data / 'acsnow_agg3_4km_1940_2023_300.tif'),

    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2008_010.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2008_030.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2008_100.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2008_300.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2100_010.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2100_030.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2100_100.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_1979_2100_300.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2009_2038_010.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2009_2038_030.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2009_2038_100.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2009_2038_300.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2039_2068_010.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2039_2068_030.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2039_2068_100.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2039_2068_300.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2069_2098_010.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2069_2098_030.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2069_2098_100.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2069_2098_300.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2070_2099_010.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2070_2099_030.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2070_2099_100.tif'),
    (fut_geo, fut_data / 'acsnow_agg3_4km_2070_2099_300.tif'),
]

#geo_and_data = geo_and_data[:1]    # DEBUG


def main():
    data_df = pd.read_pickle(akclimate_ifname).sort_values('snow_amount_kgm2')
    geo_nc, agg3_fname = geo_and_data[1]
    ds_df = downscale_snow.downscale_stations(geo_nc, agg3_fname)#.sort_values('downscaled_snow')
#    ds_df = ds_df[ds_df.station == 'AK9146']    # DEBUG
#    print(ds_df.iloc[0])    # DEBUG
#    return

    ds_df = ds_df[ds_df.snowW.notna()]
    ds_df = ds_df[ds_df.snowI4.notna()]


    print('=====================================')
#    print(ds_df.columns)
#    print(data_df.columns)

    print(ds_df[ds_df.station=='AK9146'])
#    print(ds_df.sort_values('snowI4'))
#    print(data_df.sort_values('snow_amount_kgm2'))

    ddf = data_df[['station', 'snow_amount_kgm2', 'snow_depth_m']]
    df = ds_df.merge(ddf, on='station')
    df = df[['station', 'station_name', 'lat', 'lon', 'elev_m', 'snowW', 'snowI', 'snowI4', 'snow_amount_kgm2', 'snow_depth_m']]
    df.to_pickle(config.HARNESS / 'outputs/station_snow.pik.gz')
    df.to_csv(config.HARNESS / 'outputs/station_snow.csv')
    print(df)
    print(df.columns)

def main0():
    resI = 10

    makefile = make.Makefile()

    for geo_nc, agg3_fname in geo_and_data:

#        downscale_snow.add_downscale_objective(makefile, agg3_fname, resI=resI)
#        gridW, gridI, gridD = downscale_snow._read_grids(agg3_fname, resI)
#row_files(agg3_fname, gridD)
 
        downscale_snow.add_downscale_objective(makefile, agg3_fname, resI=resI)

        rule = downscale_snow.r_consolidate_objective(agg3_fname, resI=resI)
        makefile.add(rule)

        rule = downscale_snow.r_lapse_curve(geo_nc, agg3_fname)
        makefile.add(rule)

        rule = plot_downscale.r_plot_downerr(geo_nc, agg3_fname)
        makefile.add(rule)
        print(rule)


    rule = downscale_snow.r_mean_curve(geo_and_data)
    makefile.add(rule)
    print(rule)

    makefile.generate('globalsnow2.mk', run=True, ncpu=10)




def mainxxx():
    geo_nc = config.HARNESS / 'data/waigl/wrf_era5/04km/invar/geo_em.d02.nc'
    obj = downscale_snow.Objective(geo_nc, agg3_fname)

    def optimum_lapse(elev0, elev1):
        def eval_lapse(lapse_rate):
            ds_fn = downscale_snow.NoDownscale(geo_nc, agg3_fname, elev0, elev1, lapse_rate)
            return obj.evaluate(ds_fn)
        return eval_lapse

    elev0s = list(np.arange(0,5000,400)) + [10000]
    elevss = list(zip(elev0s[:-1], elev0s[1:]))

    for elev0,elev1 in elevss:
        eval_lapse = eval_lapse_fn(elev0,elev1)

        res = scipy.optimize.minimize_scalar(
            eval_lapse, bounds=(0,0.1), method='bounded', tol=.001)
        print(f'({elev0}, {elev1}): {res}')




##    for lapse_rate in np.linspace(.02, .04, 10):
#        print(f'Lapse {lapse_rate:0.3f}: {ss:,}')

main()
#prepare_objectives()



# 
# import numpy as np
# import matplotlib.pyplot as plt
# from matplotlib.collections import LineCollection
# import cartopy.crs as ccrs
# import cartopy.feature as cfeature
# 
# # 1. Generate sample path data (Longitudes and Latitudes)
# n_points = 100
# lons = np.linspace(-120, 40, n_points)
# lats = np.sin(np.linspace(0, 3 * np.pi, n_points)) * 40 + 20
# 
# # Create a variable to color the segments by (e.g., speed, time, or index)
# colors_data = np.linspace(0, 100, n_points - 1)
# 
# # 2. Set up the Cartopy map projection
# # GeoAxes projection (how the map looks)
# map_proj = ccrs.Robinson()
# # Data projection (the coordinate system your data is in)
# data_proj = ccrs.PlateCarree()
# 
# fig, ax = plt.subplots(figsize=(10, 6), subplot_kw={'projection': map_proj})
# ax.add_feature(cfeature.LAND, facecolor='lightgray')
# ax.add_feature(cfeature.COASTLINE, linewidth=0.5)
# ax.set_global()
# 
# # 3. Transform the geographic points into map projection coordinates
# # LineCollection expects coordinates in the final display/axes CRS.
# projected_coords = map_proj.transform_points(data_proj, lons, lats)
# x = projected_coords[:, 0]
# y = projected_coords[:, 1]
# 
# # 4. Restructure individual points into separate segments
# # We have N points, which yields N-1 segments.
# # Each segment is defined by a pair of coordinates: [[x0, y0], [x1, y1]]
# points = np.array([x, y]).T.reshape(-1, 1, 2)
# segments = np.concatenate([points[:-1], points[1:]], axis=1)
# 
# # 5. Create and style the LineCollection
# lc = LineCollection(segments, cmap='plasma', linewidths=3)
# 
# # Pass the array of data that defines the color mapping
# lc.set_array(colors_data)
# 
# # 6. Add the collection to the map axis
# ax.add_collection(lc)
# 
# # Optional: Add a colorbar mapping back to your data values
# cbar = fig.colorbar(lc, ax=ax, orientation='horizontal', pad=0.05, shrink=0.7)
# cbar.set_label('Trajectory Metric Value')
# 
# plt.show()
