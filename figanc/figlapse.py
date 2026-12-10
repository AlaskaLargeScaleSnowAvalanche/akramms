import pathlib,os
import statistics
import numpy as np
import shapely
import akfigs
import matplotlib.pyplot as plt

import akramms.experiment.aksc5c as expmod
from akramms import downscale_snow,config
from uafgi.util import wrfutil,cartopyutil,cptutil,gdalutil,gisutil

idom,jdom = 83,40    # Anchorage




def print_stats(data, label):
    data = data.reshape(-1)
    print(f'Stats for {label}: mean={np.nanmean(data)}, median={np.nanmedian(data)}, mode={statistics.mode(data)}, std={np.nanstd(data)}')






def main():
    dir = pathlib.Path('figlapse')
    os.makedirs(dir, exist_ok=True)

    # Get the DEM for Anchorage
    poly = expmod.gridD.poly(idom, jdom)
    dem_tif = dir/'dem.tif'
    expmod.extract_dem(poly, dem_tif, resolution=expmod.resolution)

    isnow_tif = config.HARNESS / 'outputs' / 'wrf_era5_agg3' / 'acsnow_agg3_4km_1940_2023_030.tif'

    geo_nc = expmod.wrf_geo_nc
    
    osnow_tif = dir / 'osnow.tif'

    gridW = wrfutil.wrf_info(geo_nc)
    gridW_crs = cartopyutil.crs(gridW.wkt)
    print('gridW_crs ', gridW_crs)

    # Set up map to show South Central Alaska
    map_crs = akfigs.map_crs()
    mb = shapely.from_wkt('POLYGON ((-74568.1507070947 1607941.62451704,978745.51811548 1636969.95397279,991186.230739369 1048109.55644205,-49686.7254593174 1031521.9396102,-74568.1507070947 1607941.62451704))').bounds    # (minx, miny, maxx, maxy)
    map_extent = (mb[0], mb[2], mb[1], mb[3]) # xmin, xmax, ymin, ymax; ymin in South  (Same as fig04)


    def start_plot():
        fig,ax = plt.subplots(
            nrows=1,ncols=1,
            subplot_kw={'projection': map_crs},
            figsize=(4,3))
#            figsize=(8.5,3.5))

        ax.set_extent(map_extent, map_crs)
        return fig, ax
    # --------------------------------------------
    def finish_plot(fig, ax, ofname):
        ofname = pathlib.Path(ofname)
        ax.coastlines(resolution='50m', color='grey', linewidth=0.5)

        akfigs.plot_cities(ax, 'scalaska',
            text_kwargs=dict(
                fontdict = {'size': 7, 'color': 'black', 'fontweight': 'bold'}),
            marker_kwargs=dict(
                marker='*', markersize=2, color='black', alpha=0.9))

        # Add graticules
        if True:
            gl = ax.gridlines(draw_labels=True,
                  linewidth=0.3, color='grey', alpha=0.5, x_inline=False, y_inline=False, dms=False, linestyle='-')
            gl.xlabel_style = {'size': 9}
            gl.ylabel_style = {'size': 9}
            gl.ylabels_bottom = False



        with akfigs.TrimmedPdf(ofname) as tname:
            fig.savefig(tname, dpi=300, bbox_inches='tight', pad_inches=0.5)   # Hi-res version; add margin so text is not cut off
        plt.close()

    # ==============================================================

    # ---------------------------------------------
    fig,ax = start_plot()
    cmap,_,_ = cptutil.read_cpt('palettes/WhiteBlueGreenYellowRed.cpt')
    cmap = cptutil.discrete_cmap(12, cmap)

    gridA,acsnowA,acsnowA_nc = gdalutil.read_raster('figlapse/acsnowA.tif')
    print('acsnowA min max ', np.nanmin(acsnowA), np.nanmax(acsnowA))
    gridA_crs = cartopyutil.crs(gridA.wkt)
    pcm_acsnowA = ax.pcolormesh(
        gridA.centersx, gridA.centersy, acsnowA,
        rasterized=True,
        transform=gridA_crs, cmap=cmap, vmin=0., vmax=750)

    finish_plot(fig, ax, 'figlapse/acsnowA.pdf')


    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,3.5))
    cbar_ax = axs
    cbar = fig.colorbar(pcm_acsnowA, ax=cbar_ax, ticks=[0,250,500,750])
    cbar.ax.set_yticklabels(['0 kg/m^2', '250', '500', '750'])
    cbar.ax.tick_params(labelsize=12)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = pathlib.Path('figlapse/acsnowA_cbar.pdf')
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off



    # ---------------------------------------------
    fig,ax = start_plot()
    cmap,_,_ = cptutil.read_cpt('palettes/WhiteBlueGreenYellowRed.cpt')
    cmap = cptutil.discrete_cmap(12, cmap)

    gridA,slopeA,slopeA_nc = gdalutil.read_raster('figlapse/slopeA.tif')
    gridA_crs = cartopyutil.crs(gridA.wkt)
    pcm_slopeA = ax.pcolormesh(
        gridA.centersx, gridA.centersy, slopeA,
        rasterized=True,
        transform=gridA_crs, cmap=cmap, vmin=0.00, vmax=0.03)

    finish_plot(fig, ax, 'figlapse/slopeA.pdf')

    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,3.5))
    cbar_ax = axs
    cbar = fig.colorbar(pcm_slopeA, ax=cbar_ax, ticks=[0, .01, .02, .03])
    cbar.ax.set_yticklabels(['0%', '1%', '.2%', '3%'])
    cbar.ax.tick_params(labelsize=12)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = pathlib.Path('figlapse/slopeA_cbar.pdf')
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off


    # ---------------------------------------------
    fig,ax = start_plot()
#    cmap,_,_ = cptutil.read_cpt('palettes/WhiteBlueGreenYellowRed.cpt')
    cmap,_,_ = cptutil.read_cpt('palettes/Mai_Soul.cpt')
    cmap = cptutil.discrete_cmap(12, cmap)

    gridA,lapseA0,lapseA0_nc = gdalutil.read_raster('figlapse/lapseA0.tif')
    print('lapseA0 min max ', np.nanmin(lapseA0), np.nanmax(lapseA0))
    gridA_crs = cartopyutil.crs(gridA.wkt)
    pcm_lapseA0 = ax.pcolormesh(
        gridA.centersx, gridA.centersy, lapseA0,
        rasterized=True,
        transform=gridA_crs,
        cmap=cmap,
        vmin=0.00, vmax=0.40)

    finish_plot(fig, ax, 'figlapse/lapseA0.pdf')


    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,3.5))
    cbar_ax = axs
    cbar = fig.colorbar(pcm_lapseA0, ax=cbar_ax, ticks=[0, .1, .2, .3, .4])
    cbar.ax.set_yticklabels(['0 kg/m^3', '0.1', '0.2', '0.3', '0.4'])
    cbar.ax.tick_params(labelsize=12)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = pathlib.Path('figlapse/lapseA0_cbar.pdf')
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off




    # --------------------
    # Create the frequency histogram plot
    print_stats(lapseA0, 'lapseA0')
    plt.hist(lapseA0.reshape(-1), bins=np.arange(0,0.40001,0.01))#, edgecolor="black", color="skyblue")

    # Add chart elements
    plt.title("Computed Lapse Rate Frequencies")
    plt.xlabel("Computed Lapse Rate")
    plt.ylabel("Frequency (Counts)")

    # Display the plot
    ofname = 'figlapse/lapseA0_hist.pdf'
    with akfigs.TrimmedPdf(ofname) as tname:
        plt.savefig(tname, dpi=300, bbox_inches='tight', pad_inches=0.5)   # Hi-res version; add margin so text is not cut off
    plt.close()



    # ---------------------------------------------
    fig,ax = start_plot()
#    cmap,_,_ = cptutil.read_cpt('palettes/WhiteBlueGreenYellowRed.cpt')
    cmap,_,_ = cptutil.read_cpt('palettes/Mai_Soul.cpt')
    cmap = cptutil.discrete_cmap(12, cmap)

    gridA,lapseA_scaled,lapseA_scaled_nc = gdalutil.read_raster('figlapse/lapseA_scaled.tif')
    print('lapseA_scaled min max ', np.nanmin(lapseA_scaled), np.nanmax(lapseA_scaled))
    gridA_crs = cartopyutil.crs(gridA.wkt)
    pcm_lapseA_scaled = ax.pcolormesh(
        gridA.centersx, gridA.centersy, lapseA_scaled,
        rasterized=True,
        transform=gridA_crs,
        cmap=cmap,
        vmin=0., vmax=0.01)

    finish_plot(fig, ax, 'figlapse/lapseA_scaled.pdf')

    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,3.5))
    cbar_ax = axs
    cbar = fig.colorbar(pcm_lapseA_scaled, ax=cbar_ax, ticks=[0, .0025, .0050, .0075, .0100])
    cbar.ax.set_yticklabels(['0 kg/m^4', '0.0025', '0.0050', '0.0075', '0.0100'])
    cbar.ax.tick_params(labelsize=12)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = pathlib.Path('figlapse/lapseA_scaled_cbar.pdf')
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off


    # --------------------
    # Create the frequency histogram plot
    print_stats(lapseA_scaled, 'lapseA_scaled')
    plt.hist(lapseA_scaled.reshape(-1), bins=np.arange(0, .00400001, 0.0001))#, edgecolor="black", color="skyblue")

    # Add chart elements
    plt.title("Scaled Lapse Rate Frequencies")
    plt.xlabel("Scaled Lapse Rate")
    plt.ylabel("Frequency (Counts)")

    # Display the plot
    ofname = 'figlapse/lapseA_scaled_hist.pdf'
    with akfigs.TrimmedPdf(ofname) as tname:
        plt.savefig(tname, dpi=300, bbox_inches='tight', pad_inches=0.5)   # Hi-res version; add margin so text is not cut off
    plt.close()

    # ---------------------------------------------
    fig,ax = start_plot()
#    cmap,_,_ = cptutil.read_cpt('palettes/WhiteBlueGreenYellowRed.cpt')
    cmap,_,_ = cptutil.read_cpt('palettes/Mai_Soul.cpt')
    cmap = cptutil.discrete_cmap(12, cmap)

    gridA,lapseA,lapseA_nc = gdalutil.read_raster('figlapse/lapseA.tif')
    print('lapseA min max ', np.nanmin(lapseA), np.nanmax(lapseA))
    gridA_crs = cartopyutil.crs(gridA.wkt)
    pcm_lapseA = ax.pcolormesh(
        gridA.centersx, gridA.centersy, lapseA,
        rasterized=True,
        transform=gridA_crs,
        cmap=cmap,
        vmin=0.0, vmax=0.60)

    finish_plot(fig, ax, 'figlapse/lapseA.pdf')


    # ---------- The colorbar
    fig,axs = plt.subplots(
        nrows=1,ncols=1,
        figsize=(8.5,3.5))
    cbar_ax = axs
    cbar = fig.colorbar(pcm_lapseA, ax=cbar_ax, ticks=[0, .15, .3, .45, .6])
    cbar.ax.set_yticklabels(['0 kg/m^3', '0.15', '0.30', '0.45', '0.60'])
    cbar.ax.tick_params(labelsize=12)
    cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

    ofname = pathlib.Path('figlapse/lapseA_cbar.pdf')
    with akfigs.TrimmedPdf(ofname) as tname:
        fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off




main()



