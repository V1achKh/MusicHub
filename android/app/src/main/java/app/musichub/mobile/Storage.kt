package app.musichub.mobile

import android.content.Context
import androidx.room.*
import java.io.File
import java.security.MessageDigest
import kotlinx.coroutines.flow.Flow

@Entity data class Cached(@PrimaryKey val name:String,val json:String)
@Entity data class SavedTrack(@PrimaryKey val id:String,val title:String,val artist:String,val album:String,val bytes:Long)
@Entity data class Pending(@PrimaryKey val key:String,val path:String,val json:String,val method:String,val at:Long)
@Dao interface HubDao {
    @Query("SELECT * FROM Cached WHERE name=:name") suspend fun get(name:String):Cached?
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun cache(page:Cached)
    @Query("DELETE FROM Cached WHERE name IN (SELECT name FROM Cached ORDER BY rowid DESC LIMIT -1 OFFSET 64)") suspend fun trim()
    @Query("SELECT * FROM SavedTrack ORDER BY artist,title") fun saved(): Flow<List<SavedTrack>>
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun save(track:SavedTrack)
    @Query("DELETE FROM SavedTrack WHERE id=:id") suspend fun remove(id:String)
    @Query("SELECT COALESCE(SUM(bytes),0) FROM SavedTrack") suspend fun space():Long
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun enqueue(p:Pending)
    @Query("SELECT * FROM Pending ORDER BY at,key LIMIT 100") suspend fun first():List<Pending>
    @Query("DELETE FROM Pending WHERE `key`=:key AND at=:at") suspend fun done(key:String,at:Long)
    @Query("DELETE FROM Pending WHERE method='POST' AND path='/v1/me/playback/events'") suspend fun purgeHistory()
}
@Database(entities=[Cached::class,SavedTrack::class,Pending::class],version=1,exportSchema=false)
abstract class HubDB:RoomDatabase() {
    abstract fun dao():HubDao
    companion object {
        @Volatile private var instance:HubDB?=null
        fun get(ctx:Context):HubDB = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(ctx.applicationContext,HubDB::class.java,"music-hub").build().also{instance=it}
        }
    }
}
fun privateAudio(ctx:Context,id:String):File {
    val hex=MessageDigest.getInstance("SHA-256").digest(id.toByteArray()).joinToString(""){"%02x".format(it)}
    return File(File(ctx.filesDir,"offline").apply{mkdirs()},hex+".audio")
}
